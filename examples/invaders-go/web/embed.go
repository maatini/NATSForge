package web

import (
	"embed"
	"io/fs"
)

//go:embed all:templates all:static
var content embed.FS

// Templates returns the embedded template filesystem.
func Templates() fs.FS {
	sub, err := fs.Sub(content, "templates")
	if err != nil {
		panic(err)
	}
	return sub
}

// Static returns the embedded static asset filesystem.
func Static() fs.FS {
	sub, err := fs.Sub(content, "static")
	if err != nil {
		panic(err)
	}
	return sub
}
