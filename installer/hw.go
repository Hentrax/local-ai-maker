package main

import (
	"context"
	"fmt"
	"os/exec"
	"strconv"
	"strings"
	"time"
)

// GPU is one Nvidia card as reported by nvidia-smi. Compute is its compute capability
// ("8.9"), empty when nvidia-smi could not report it.
type GPU struct {
	Name    string
	VRAMMB  int
	Driver  string
	Compute string
}

// ParseNvidiaSmi reads `nvidia-smi --query-gpu=name,memory.total,driver_version[,compute_cap]
// --format=csv,noheader,nounits`. A name may contain commas, so columns are read from the end;
// a last column below 20 is the compute capability (a driver version is always above 300).
func ParseNvidiaSmi(text string) []GPU {
	var out []GPU
	for _, line := range strings.Split(text, "\n") {
		parts := strings.Split(strings.TrimSpace(line), ",")
		if len(parts) < 3 {
			continue
		}
		for i := range parts {
			parts[i] = strings.TrimSpace(parts[i])
		}
		compute := ""
		if n := len(parts); n >= 4 {
			if cc, err := strconv.ParseFloat(parts[n-1], 64); err == nil && cc < 20 {
				compute, parts = parts[n-1], parts[:n-1]
			}
		}
		n := len(parts)
		mem, err := strconv.ParseFloat(parts[n-2], 64)
		if err != nil {
			continue
		}
		out = append(out, GPU{Name: strings.Join(parts[:n-2], ","), VRAMMB: int(mem), Driver: parts[n-1], Compute: compute})
	}
	return out
}

func detectGPUs(ctx context.Context) []GPU {
	ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	for _, query := range []string{"name,memory.total,driver_version,compute_cap", "name,memory.total,driver_version"} {
		out, err := exec.CommandContext(ctx, "nvidia-smi", "--query-gpu="+query, "--format=csv,noheader,nounits").Output()
		if err == nil {
			return ParseNvidiaSmi(string(out))
		}
	}
	return nil
}

// Generation sorts a card by its compute capability: "ok" for RTX 40 / 50 and newer (8.9+, the
// tested configuration: fp8 and sage attention), "untested" for RTX 30 (8.0 to 8.8: it runs, but
// without fp8 acceleration the video is slower), "unsupported" below (RTX 20 and older), and
// "unknown" when nvidia-smi did not report it.
func Generation(compute string) string {
	cc, err := strconv.ParseFloat(compute, 64)
	switch {
	case compute == "" || err != nil:
		return "unknown"
	case cc >= 8.9:
		return "ok"
	case cc >= 8.0:
		return "untested"
	default:
		return "unsupported"
	}
}

func bestGPU(gpus []GPU) GPU {
	best := gpus[0]
	for _, g := range gpus {
		if g.VRAMMB > best.VRAMMB {
			best = g
		}
	}
	return best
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
		best := bestGPU(m.GPUs)
		if Generation(best.Compute) == "unsupported" {
			out = append(out, fmt.Sprintf("%s is too old (compute capability %s): Local AI Maker needs an Nvidia RTX 30 series "+
				"or newer, and is tested on RTX 40 and 50 series.", best.Name, best.Compute))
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
	if m.FreeGB > 0 && s.MinDiskGB > 0 && m.FreeGB < float64(s.MinDiskGB) {
		out = append(out, fmt.Sprintf("Not enough free disk space: %.0f GB free, %d GB are required (the models come on top of the engines).",
			m.FreeGB, s.MinDiskGB))
	}
	return out
}

// Warnings list what does not stop the install but is outside the tested configuration
// (Nvidia RTX 40 or 50 series).
func (s *Stack) Warnings(m Machine) []string {
	if len(m.GPUs) == 0 {
		return nil
	}
	best := bestGPU(m.GPUs)
	switch Generation(best.Compute) {
	case "untested":
		return []string{fmt.Sprintf("%s (RTX 30 series or similar) is not tested: it should work, but without fp8 "+
			"acceleration the video takes noticeably longer. Tested on RTX 40 and 50 series.", best.Name)}
	case "unknown":
		return []string{fmt.Sprintf("Could not read the generation of %s. Local AI Maker is tested on RTX 40 and 50 series; "+
			"older cards may be slower or fail.", best.Name)}
	}
	return nil
}

func detectMachine(ctx context.Context, root string) Machine {
	return Machine{GPUs: detectGPUs(ctx), RAMGB: totalRAMGB(), FreeGB: freeDiskGB(root)}
}
