package server

import "embed"

// The HTML templates and static assets live next to the package that serves
// them because Go's //go:embed directive cannot reach parent directories.
// They are still exposed at the public /static/ URL.
//
//go:embed templates static
var assetsFS embed.FS
