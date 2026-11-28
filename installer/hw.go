package main

import (
	"context"
	"fmt"
	"os/exec"
	"strconv"
	"strings"
	"time"
)

// GPU is one Nvidia card as reported by nvidia-smi.
type GPU struct {
	Name   string
	VRAMMB int
	Driver string
}

// ParseNvidiaSmi reads `nvidia-smi --query-gpu=name,memory.total,driver_version
// --format=csv,noheader,nounits`.
func ParseNvidiaSmi(text string) []GPU {
	var out []GPU
	for _, line := range strings.Split(text, "\n") {
		parts := strings.Split(strings.TrimSpace(line), ",")
		if len(parts) < 3 {
			continue
		}
		n := len(parts)
		mem, err := strconv.ParseFloat(strings.TrimSpace(parts[n-2]), 64)
		if err != nil {
			continue
		}
		out = append(out, GPU{
			Name:   strings.TrimSpace(strings.Join(parts[:n-2], ",")),
			VRAMMB: int(mem),
			Driver: strings.TrimSpace(parts[n-1]),
		})
	}
	return out
}

func detectGPUs(ctx context.Context) []GPU {
	ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	out, err := exec.CommandContext(ctx, "nvidia-smi",
		"--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits").Output()
	if err != nil {
		return nil
	}
	return ParseNvidiaSmi(string(out))
}

// DriverAtLeast compares "581.15" with "580.0" numerically, part by part.
func DriverAtLeast(have, min string) bool {
	h, m := strings.Split(have, "."), strings.Split(min, ".")
	for i := 0; i < len(m); i++ {
		mv, _ := strconv.Atoi(m[i])
		hv := 0
		if i < len(h) {
			hv, _ = strconv.Atoi(h[i])
		}
		if hv != mv {
			return hv > mv
		}
	}
	return true
}

// Machine is what the checks look at.
type Machine struct {
	GPUs   []GPU
	RAMGB  float64
	FreeGB float64
}

// Problems lists what stops the install; an empty list means the machine is fine.
// VRAM is compared in decimal GB (a "12 GB" card reports about 12 288 MiB), RAM with
// a 10 % margin (the system keeps some), as the reader does.
func (s *Stack) Problems(m Machine) []string {
	var out []string
	if len(m.GPUs) == 0 {
		out = append(out, "No Nvidia GPU detected (nvidia-smi found nothing). An Nvidia card is required.")
	} else {
		best := m.GPUs[0]
		for _, g := range m.GPUs {
			if g.VRAMMB > best.VRAMMB {
				best = g
			}
		}
		if s.MinVRAMGB > 0 && best.VRAMMB < s.MinVRAMGB*1000 {
			out = append(out, fmt.Sprintf("Not enough VRAM: %.1f GB found on %s, %d GB required.",
				float64(best.VRAMMB)/1024, best.Name, s.MinVRAMGB))
		}
		if s.MinDriver != "" && !DriverAtLeast(best.Driver, s.MinDriver) {
			out = append(out, fmt.Sprintf("The Nvidia driver %s is too old for CUDA 13: version %s or newer is required. "+
				"Update it from https://www.nvidia.com/drivers", best.Driver, s.MinDriver))
		}
	}
	if m.RAMGB > 0 && s.MinRAMGB > 0 && m.RAMGB < float64(s.MinRAMGB)*0.9 {
		out = append(out, fmt.Sprintf("Not enough RAM: %.0f GB found, %d GB required.", m.RAMGB, s.MinRAMGB))
	}
	if m.FreeGB > 0 && s.EstimatedGB > 0 && m.FreeGB < float64(s.EstimatedGB) {
		out = append(out, fmt.Sprintf("Not enough free disk space: %.0f GB free, about %d GB needed for the stack (models come on top).",
			m.FreeGB, s.EstimatedGB))
	}
	return out
}

func detectMachine(ctx context.Context, root string) Machine {
	return Machine{GPUs: detectGPUs(ctx), RAMGB: totalRAMGB(), FreeGB: freeDiskGB(root)}
}
