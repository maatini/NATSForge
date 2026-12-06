package web

import (
	"bytes"
	"embed"
	"html/template"
	"io/fs"
	"mime"
	"net/http"
	"path"
)

//go:embed templates/*.html
var templatesFS embed.FS

//go:embed static/*
var staticFS embed.FS

// server bundles the parsed templates and the per-browser session store.
type server struct {
	store *sessionStore
	tmpl  *template.Template
}

// NewServer builds the HTTP handler for the whole game. It is the single
// public entry point used by main and by the tests.
func NewServer() http.Handler {
	tmpl := template.Must(template.New("invaders").Funcs(template.FuncMap{
		"pct": formatPercent,
	}).ParseFS(templatesFS, "templates/*.html"))

	s := &server{
		store: newSessionStore(),
		tmpl:  tmpl,
	}

	mux := http.NewServeMux()
	mux.HandleFunc("GET /{$}", s.handleIndex)
	mux.HandleFunc("GET /state", s.handleState)
	mux.HandleFunc("POST /input/{action}", s.handleInput)
	mux.HandleFunc("POST /restart", s.handleRestart)
	mux.HandleFunc("GET /static/{path...}", s.handleStatic)

	return s.store.middleware(mux)
}

// handleIndex serves the full page shell. It does not advance the simulation;
// the board starts polling immediately and drives the game from then on.
func (s *server) handleIndex(w http.ResponseWriter, r *http.Request) {
	sess := sessionFrom(r)

	sess.mu.Lock()
	view := buildBoardView(sess.game.Snapshot())
	sess.mu.Unlock()

	s.render(w, "index", view)
}

// handleState advances the simulation by one fixed tick and returns the board
// fragment that HTMX swaps into place.
func (s *server) handleState(w http.ResponseWriter, r *http.Request) {
	sess := sessionFrom(r)

	sess.mu.Lock()
	sess.game.Step(stateTickSeconds)
	view := buildBoardView(sess.game.Snapshot())
	sess.mu.Unlock()

	s.render(w, "board", view)
}

// handleInput applies one control action. Inputs are intentionally tiny and
// side-effect free apart from changing held-key state.
func (s *server) handleInput(w http.ResponseWriter, r *http.Request) {
	action := r.PathValue("action")
	sess := sessionFrom(r)

	sess.mu.Lock()
	switch action {
	case "left-start":
		sess.game.SetMove(-1, true)
	case "left-stop":
		sess.game.SetMove(-1, false)
	case "right-start":
		sess.game.SetMove(1, true)
	case "right-stop":
		sess.game.SetMove(1, false)
	case "fire":
		sess.game.RequestFire()
	case "release":
		sess.game.SetMove(-1, false)
		sess.game.SetMove(1, false)
	default:
		sess.mu.Unlock()
		http.Error(w, "unknown input action", http.StatusBadRequest)
		return
	}
	sess.mu.Unlock()

	w.WriteHeader(http.StatusNoContent)
}

// handleRestart starts a fresh game for the calling session.
func (s *server) handleRestart(w http.ResponseWriter, r *http.Request) {
	sess := sessionFrom(r)

	sess.mu.Lock()
	sess.game.Reset()
	sess.mu.Unlock()

	w.WriteHeader(http.StatusNoContent)
}

// handleStatic serves the embedded stylesheet and behaviour script.
func (s *server) handleStatic(w http.ResponseWriter, r *http.Request) {
	name := path.Join("static", r.PathValue("path"))
	data, err := fs.ReadFile(staticFS, name)
	if err != nil {
		http.NotFound(w, r)
		return
	}
	if ct := mime.TypeByExtension(path.Ext(name)); ct != "" {
		w.Header().Set("Content-Type", ct)
	}
	w.Write(data)
}

func (s *server) render(w http.ResponseWriter, templateName string, data any) {
	var buf bytes.Buffer
	if err := s.tmpl.ExecuteTemplate(&buf, templateName, data); err != nil {
		http.Error(w, "failed to render template", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Write(buf.Bytes())
}
