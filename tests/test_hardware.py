from local_ai_maker import hardware
from local_ai_maker.hardware import Gpu

REQ = {"gpu": "nvidia", "vram_gb": 12, "ram_gb": 32, "disk_gb": 50}


def test_parse_nvidia_smi():
    out = "NVIDIA GeForce RTX 3060, 12288\nNVIDIA RTX A4000, Laptop GPU, 8192\n\n"
    gpus = hardware.parse_nvidia_smi(out)
    assert gpus == [Gpu("NVIDIA GeForce RTX 3060", 12288), Gpu("NVIDIA RTX A4000, Laptop GPU", 8192)]


def test_parse_nvidia_smi_garbage():
    assert hardware.parse_nvidia_smi("No devices were found\n") == []
    assert hardware.parse_nvidia_smi("") == []


def test_compare_ok():
    assert hardware.compare(REQ, [Gpu("x", 12288)], 32, 60) == []


def test_compare_problems():
    problems = hardware.compare(REQ, [Gpu("x", 8192)], 16, 10)
    assert len(problems) == 3
    assert "VRAM" in problems[0] and "RAM" in problems[1] and "disk" in problems[2]


def test_compare_no_gpu():
    assert "No Nvidia GPU" in hardware.compare(REQ, [], 64, 100)[0]


def test_compare_uses_best_gpu():
    assert hardware.compare({"vram_gb": 12}, [Gpu("a", 4096), Gpu("b", 24576)], 0, 0) == []


def test_free_disk_walks_up_to_existing_parent(tmp_path):
    assert hardware.free_disk_gb(tmp_path / "does" / "not" / "exist") > 0
