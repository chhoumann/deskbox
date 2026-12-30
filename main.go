// Command deskbox starts private Linux desktops for testing GUI apps, and passes on what is to be done in them. Each
// one is a Docker container. Everything that reads or changes a desktop is done by a program in the image, which
// image/PROTOCOL.md describes.
package main

import (
	"archive/tar"
	"bytes"
	"embed"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"os/exec"
	"strings"
)

// The files that the image is built from. Every deskbox can build its own image with them.
//
//go:embed image
var imageFiles embed.FS

// The version is written in one place, the Dockerfile, so that the program and its image cannot differ.
var version = func() string {
	dockerfile, _ := imageFiles.ReadFile("image/Dockerfile")
	_, after, _ := strings.Cut(string(dockerfile), "\nENV DESKBOX_VERSION=")
	number, _, _ := strings.Cut(after, "\n")
	return number
}()

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintf(os.Stderr, "deskbox: %v\n", err)
		if _, wrong := errors.AsType[usageError](err); wrong {
			os.Exit(2)
		}
		os.Exit(1)
	}
}

// build makes the image of this version on this host.
func build() error {
	files, err := fs.Sub(imageFiles, "image")
	if err != nil {
		return err
	}
	var context bytes.Buffer
	archive := tar.NewWriter(&context)
	if err := archive.AddFS(files); err != nil {
		return err
	}
	if err := archive.Close(); err != nil {
		return err
	}
	docker := exec.Command("docker", "build", "--tag", builtImage(), "-")
	docker.Stdin, docker.Stdout, docker.Stderr = &context, os.Stdout, os.Stderr
	if err := explained(docker.Run()); err != nil {
		return fmt.Errorf("Docker did not build the image: %w", err)
	}
	return nil
}
