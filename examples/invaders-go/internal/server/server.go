// Package server exposes the Space Invaders engine over HTTP.
//
// Game state lives in memory, one game per cookie-backed session. Every
// response is rendered from a game.Snapshot, so templates never touch live
// engine state.
package server

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"html/template"
	"io/fs"
	"net/http"
	"strconv"
	"sync"
	"sync/atomic"
	"time"

	"spaceinvaders/internal/game"
)

const sessionCookieName = "si_session"

// session is one player's game, guarded by its own mutex.
type session struct {
	mu   sync.Mutex
	game *game.Game
}

// sessionStore maps opaque IDs to sessions. Its mutex only guards the map.
type sessionStore struct {
	mu sync.Mutex
	m  map[string]*session
}

func newSessionStore() *sessionStore {
	return &sessionStore{m: make(map[string]*session)}
}

// getOrCreate returns the session for id, allocating a new one when id is
// empty or unknown. newID is non-empty only when a fresh session was created.
func (st *sessionStore) getOrCreate(id string) (sess *session, newID string) {
	st.mu.Lock()
	defer st.mu.Unlock()

	if id != "" {
		if existing, ok := st.m[id]; ok {
			return existing, ""
		}
	}

	newID = randomSessionID()
	sess = &session{game: game.New()}
	st.m[newID] = sess
	return sess, newID
}

// get returns the session for id, or nil. It exists for same-package tests.
func (st *sessionStore) get(id string) *session {
	st.mu.Lock()
	defer st.mu.Unlock()
	return st.m[id]
}

var fallbackIDCounter atomic.Uint64

func randomSessionID() string {
	var b [16]byte
	if _, err := rand.Read(b[:]); err == nil {
		return hex.EncodeToString(b[:])
	}
	// crypto/rand failing is effectively impossible on supported platforms;
	// still avoid returning an empty ID by deriving one deterministically.
	seed := strconv.FormatInt(time.Now().UnixNano(), 10) +
		strconv.FormatUint(fallbackIDCounter.Add(1), 10)
	sum := sha256.Sum256([]byte(seed))
	return hex.EncodeToString(sum[:16])
}

// Server wires the session store and parsed templates to an http.Handler.
type Server struct {
	sessions *sessionStore
	tmpl     *template.Template
}

// New parses the embedded templates and returns a ready server.
func New() (*Server, error) {
	tmpl, err := template.ParseFS(assetsFS, "templates/*.html")
	if err != nil {
		return nil, fmt.Errorf("parse templates: %w", err)
	}
	return &Server{
		sessions: newSessionStore(),
		tmpl:     tmpl,
	}, nil
}

// Handler returns the HTTP routing table.
func (s *Server) Handler() http.Handler {
	staticFS, err := fs.Sub(assetsFS, "static")
	if err != nil {
		// static is embedded at build time; a missing tree is a programmer
		// error, not a runtime condition.
		panic("server: static assets unavailable: " + err.Error())
	}

	mux := http.NewServeMux()
	mux.HandleFunc("GET /", s.handleIndex)
	mux.HandleFunc("POST /game/tick", s.handleTick)
	mux.HandleFunc("POST /game/input", s.handleInput)
	mux.HandleFunc("POST /game/shoot", s.handleShoot)
	mux.HandleFunc("POST /game/restart", s.handleRestart)
	mux.Handle("GET /static/", http.StripPrefix("/static/", http.FileServer(http.FS(staticFS))))
	return mux
}

func (s *Server) handleIndex(w http.ResponseWriter, r *http.Request) {
	sess := s.session(w, r)

	var buf bytes.Buffer
	sess.mu.Lock()
	snap := sess.game.Snapshot()
	err := s.tmpl.ExecuteTemplate(&buf, "index.html", snap)
	sess.mu.Unlock()

	if err != nil {
		http.Error(w, "render error", http.StatusInternalServerError)
		return
	}
	writeHTML(w, buf.Bytes())
}

func (s *Server) handleTick(w http.ResponseWriter, r *http.Request) {
	sess := s.session(w, r)
	s.updateBoard(w, sess, func(sess *session) {
		sess.game.Tick()
	})
}

func (s *Server) handleShoot(w http.ResponseWriter, r *http.Request) {
	sess := s.session(w, r)
	s.updateBoard(w, sess, func(sess *session) {
		sess.game.Shoot()
	})
}

func (s *Server) handleRestart(w http.ResponseWriter, r *http.Request) {
	sess := s.session(w, r)
	s.updateBoard(w, sess, func(sess *session) {
		sess.game = game.New()
	})
}

func (s *Server) handleInput(w http.ResponseWriter, r *http.Request) {
	var dir game.Direction
	switch r.FormValue("direction") {
	case "left":
		dir = game.DirLeft
	case "right":
		dir = game.DirRight
	case "stop":
		dir = game.DirNone
	default:
		http.Error(w, "invalid direction", http.StatusBadRequest)
		return
	}

	sess := s.session(w, r)
	s.updateBoard(w, sess, func(sess *session) {
		sess.game.SetDirection(dir)
	})
}

// updateBoard mutates the session game under its lock, renders the board
// partial into memory, and only then writes the response.
func (s *Server) updateBoard(w http.ResponseWriter, sess *session, mutate func(*session)) {
	var buf bytes.Buffer

	sess.mu.Lock()
	if mutate != nil {
		mutate(sess)
	}
	snap := sess.game.Snapshot()
	err := s.tmpl.ExecuteTemplate(&buf, "board", snap)
	sess.mu.Unlock()

	if err != nil {
		http.Error(w, "render error", http.StatusInternalServerError)
		return
	}
	writeHTML(w, buf.Bytes())
}

// session resolves the current session, creating one and setting the cookie
// when needed.
func (s *Server) session(w http.ResponseWriter, r *http.Request) *session {
	id := ""
	if c, err := r.Cookie(sessionCookieName); err == nil {
		id = c.Value
	}

	sess, newID := s.sessions.getOrCreate(id)
	if newID != "" {
		http.SetCookie(w, &http.Cookie{
			Name:     sessionCookieName,
			Value:    newID,
			Path:     "/",
			HttpOnly: true,
			SameSite: http.SameSiteLaxMode,
		})
	}
	return sess
}

func writeHTML(w http.ResponseWriter, body []byte) {
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(body)
}
