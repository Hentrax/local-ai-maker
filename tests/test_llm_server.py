from local_ai_maker import llm_server as ls


def test_split_args_quotes_and_backslashes():
    args = ls.split_args('--threads 8 --reasoning-budget-message "Time is up. Stop now." --lora C:\\models\\x.gguf')
    assert args == ["--threads", "8", "--reasoning-budget-message", "Time is up. Stop now.",
                    "--lora", "C:\\models\\x.gguf"]


def test_split_args_empty():
    assert ls.split_args("") == []
    assert ls.split_args(None) == []


def test_build_command_drops_options_we_own():
    cmd = ls.build_command("llama-server.exe", "m.gguf", 4096, 5000,
                           "--port 1 -c 99 -m other.gguf --host 0.0.0.0 --ctx-size=7 --threads 2 --flash-attn on")
    assert cmd[:9] == ["llama-server.exe", "-m", "m.gguf", "-c", "4096", "--host", "127.0.0.1", "--port", "5000"]
    assert cmd[9:] == ["--threads", "2", "--flash-attn", "on"]


def test_build_command_keeps_flags_without_value():
    cmd = ls.build_command("s", "m", 1, 2, "--mlock --threads 4")
    assert "--mlock" in cmd and "--threads" in cmd


def test_comfy_command_takes_the_template_args_but_not_our_options():
    from local_ai_maker import comfy_server as cs
    cmd = cs.build_command("py", 9000, ["--use-sage-attention", "--port", "1", "--fast", "fp16_accumulation"])
    assert cmd == ["py", "main.py", "--listen", "127.0.0.1", "--port", "9000",
                   "--use-sage-attention", "--fast", "fp16_accumulation"]
    assert cs.build_command("py", 9000) == ["py", "main.py", "--listen", "127.0.0.1", "--port", "9000"]
