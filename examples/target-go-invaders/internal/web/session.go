package web

import (
	"context"
	"crypto/rand"
	"encoding/binary"
	"encoding/hex"
	"net/http"
	"sync"
	"time"

	"example.com/invaders/internal/game"
)

const (
	sessionCookieName = "invaders_sid"
	// stateTickSeconds is the fixed simulation delta applied on every poll.
	// Using a fixed delta keeps the server deterministic and independent of
	// request timing.
	stateTickSeconds = 0.05
)

// session owns one player's game. The mutex serialises access because HTMX
// polling, key presses and restarts arrive as independent HTTP requests.
type session struct {
	id   string
	mu   sync.Mutex
	game *game.Game
}

// sessionStore maps opaque session IDs to games. It never evicts entries,
// which is acceptable for a demo but would need a TTL strategy in production.
type sessionStore struct {
	mu       sync.Mutex
	sessions map[string]*session
}

func newSessionStore() *sessionStore {
	return &sessionStore{sessions: make(map[string]*session)}
}

// middleware resolves the caller's session (creating one when necessary),
// stores it in the request context and sets the session cookie.
func (st *sessionStore) middleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		sess, created := st.getOrCreate(r)
		if created {
			http.SetCookie(w, &http.Cookie{
				Name:     sessionCookieName,
				Value:    sess.id,
				Path:     "/",
				HttpOnly: true,
				SameSite: http.SameSiteLaxMode,
			})
		}
		ctx := context.WithValue(r.Context(), sessionContextKey{}, sess)
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}

func (st *sessionStore) getOrCreate(r *http.Request) (*session, bool) {
	if cookie, err := r.Cookie(sessionCookieName); err == nil && cookie.Value != "" {
		st.mu.Lock()
		sess, ok := st.sessions[cookie.Value]
		st.mu.Unlock()
		if ok {
			return sess, false
		}
	}

	sess := &session{id: newSessionID(), game: game.New(randomSeed())}
	st.mu.Lock()
	st.sessions[sess.id] = sess
	st.mu.Unlock()
	return sess, true
}

type sessionContextKey struct{}

func sessionFrom(r *http.Request) *session {
	sess, _ := r.Context().Value(sessionContextKey{}).(*session)
	return sess
}

func newSessionID() string {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return time.Now().UTC().Format("20060102150405.000000000")
	}
	return hex.EncodeToString(b[:])
}

func randomSeed() int64 {
	var b [8]byte
	if _, err := rand.Read(b[:]); err != nil {
		return time.Now().UnixNano()
	}
	return int64(binary.LittleEndian.Uint64(b[:]))
}
