// Command invaders serves a browser-playable Space Invaders game. All game
// logic runs on the server; the browser renders HTML fragments delivered by
// HTMX.
package main

import (
	"errors"
	"flag"
	"log"
	"net/http"
	"time"

	"example.com/invaders/internal/web"
)

func main() {
	addr := flag.String("addr", ":8080", "HTTP listen address")
	flag.Parse()

	server := &http.Server{
		Addr:              *addr,
		Handler:           web.NewServer(),
		ReadHeaderTimeout: 5 * time.Second,
	}

	log.Printf("Space Invaders läuft auf http://localhost%s", *addr)
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatalf("server error: %v", err)
	}
}
