// Command spaceinvaders serves the browser game.
package main

import (
	"log"
	"net/http"
	"os"

	"spaceinvaders/internal/server"
)

func main() {
	srv, err := server.New()
	if err != nil {
		log.Fatalf("space invaders: %v", err)
	}

	port := os.Getenv("PORT")
	if port == "" {
		port = "8080"
	}
	addr := ":" + port

	log.Printf("Space Invaders läuft auf http://localhost%s", addr)
	if err := http.ListenAndServe(addr, srv.Handler()); err != nil {
		log.Fatalf("space invaders: %v", err)
	}
}
