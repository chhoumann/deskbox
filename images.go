package main

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"strings"
)

func builtImage() string     { return "deskbox:" + version }
func publishedImage() string { return "ghcr.io/chhoumann/deskbox:" + version }

func present(ctx context.Context, image string) (bool, error) {
	id, err := docker(ctx, "images", "-q", "--", image)
	return strings.TrimSpace(id) != "", err
}

// defaultImage returns the image of this version: the one built on this host if there is one, otherwise the published
// one.
func defaultImage(ctx context.Context) (string, error) {
	for _, image := range []string{builtImage(), publishedImage()} {
		if here, err := present(ctx, image); err != nil || here {
			return image, err
		}
	}
	fmt.Fprintf(os.Stderr, "Downloading %s (about 330 MB, once) ...\n", publishedImage())
	if _, err := docker(ctx, "pull", "--quiet", publishedImage()); err != nil {
		return "", fmt.Errorf("Could not download %s: %w\nBuild it on this host instead, which takes a few minutes: "+
			"deskbox build", publishedImage(), err)
	}
	return publishedImage(), nil
}

// chosenImage returns the image to start, which is the default one if none is named. It refuses one of another version.
func chosenImage(ctx context.Context, image string) (string, error) {
	if image == "" {
		ours, err := defaultImage(ctx)
		if err != nil {
			return "", err
		}
		image = ours
	} else if here, err := present(ctx, image); err != nil {
		return "", err
	} else if !here {
		return "", fmt.Errorf("Image %s is not on this host. Build or pull it first.", image)
	}
	said, err := docker(ctx, "image", "inspect", "--format", "{{json .Config.Labels}}", "--", image)
	if err != nil {
		return "", err
	}
	var labels map[string]string
	if err := json.Unmarshal([]byte(said), &labels); err != nil {
		return "", err
	}
	if its := labels["deskbox.version"]; its != version {
		return "", fmt.Errorf("Image %s was built from deskbox %s, and this is %s. Build it again FROM %s",
			image, oldVersion(its), version, publishedImage())
	}
	return image, nil
}
