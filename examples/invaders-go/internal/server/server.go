// Package server adapts the pure game engine to HTTP and WebSocket.
package server

import (
	"bytes"
	"html/template"
	"log/slog"
	"net/http"

	"spaceinvaders/web"
)

type server struct {
	logger    *slog.Logger
	templates *template.Template
}

// New returns the HTTP handler for the Space Invaders application.
func New(logger *slog.Logger) http.Handler {
	if logger == nil {
		logger = slog.Default()
	}

	templates, err := template.ParseFS(web.Templates(), "index.html")
	if err != nil {
		panic("server: parsing templates: " + err.Error())
	}

	srv := &server{logger: logger, templates: templates}

	mux := http.NewServeMux()
	mux.HandleFunc("GET /", srv.handleIndex)
	mux.Handle("GET /static/", http.StripPrefix("/static/", http.FileServerFS(web.Static())))
	mux.HandleFunc("GET /ws", srv.handleWebSocket)
	return mux
}

func (s *server) handleIndex(w http.ResponseWriter, r *http.Request) {
	var buf bytes.Buffer
	if err := s.templates.ExecuteTemplate(&buf, "index.html", nil); err != nil {
		s.logger.Error("rendering index", "err", err)
		http.Error(w, http.StatusText(http.StatusInternalServerError), http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	_, _ = w.Write(buf.Bytes())
}
