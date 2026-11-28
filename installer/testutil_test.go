package main

import "io"

func devNull() io.Writer { return io.Discard }
