# Small local-model execution diagnostic

The original benchmark's Ollama endpoint was unavailable. A later bounded CPU-only smoke run exercised the unchanged three-case extraction CLI with a much smaller model: **Qwen2.5-0.5B-Instruct Q4_K_M**, not the planned Qwen2.5 7B model. This was a single exploratory execution diagnostic, not an independent benchmark or a timed human review study.

| Filing | Rules exact field sets | Model prompt / generated tokens | Result |
|---|---:|---|---|
| Kentucky | 2/8 | 2,726 / 768 | Output limit reached; nested objects rather than the requested ID arrays. |
| Indiana | 0/8 | 4,301 / 768 | Output limit reached; nested objects rather than ID arrays. |
| Missouri | 1/8 | Partial generation (673 generated tokens at last logged progress) | Adapter timed out after 170 seconds. No complete response. |

Zero of three model attempts returned a valid packet. The CLI stopped all three with an HTTP error, without approval, scenario calculation or fallback proposal. Model exact-field precision and citation precision are **undefined**, not zero. The output cap and timeout constrain this result; do not attribute it solely to the underlying model. The original 7B benchmark, improvement target, and reviewer-time outcome remain unmeasured.

## Recorded execution configuration

- Official [llama.cpp b13733 CPU x64 build](https://github.com/ggml-org/llama.cpp/releases/download/b13733/llama-b13733-bin-ubuntu-x64.tar.gz), 24,844,284 bytes. SHA-256 `c802158d8e14a35c5ea9283627ffef40bcbcb52e5bb67a0584050f3eaa81877e`.
- Official [Qwen2.5-0.5B-Instruct Q4_K_M GGUF](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf), 491,400,032 bytes. SHA-256 `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`.
- Both downloads were verified against the published hashes. CPU only; one slot; two threads for prompt and generation; 16,384-token context, 768-token output cap. A memory guard stopped inference if available memory fell below 3 GiB; it did not trigger. All services bound to loopback and stopped after the run. No credentials or paid services.
- Exact engine command, relative to a working directory containing the extracted binary and downloaded model:

```sh
nice -n 10 ./llama-b13733/llama-server -m model.gguf \
  --alias 'qwen2.5:0.5b-q4_k_m-llamacpp' -ngl 0 -c 16384 \
  -t 2 -tb 2 -np 1 -b 256 -ub 128 --host 127.0.0.1 --port 18081
```

The unchanged tariff CLI expects an Ollama chat endpoint at loopback port 11434. A temporary local adapter forwarded the original messages without adding or altering the prompt to llama.cpp's loopback `/v1/chat/completions`, with model alias above, temperature 0, seed 2026, max_tokens 768, stream false, response_format type json_object, and a 170-second request timeout. It rejected any non-stop finish instead of forwarding incomplete content, otherwise returned the original response text at `message.content` in Ollama's JSON envelope. The same fixture and gold files were used in the rules and model calls. Command from tariff-lab/agent, with that adapter running:

```sh
for case in kentucky indiana missouri; do
  python review.py extract "$case" --mode model --model qwen2.5:0.5b-q4_k_m-llamacpp
done
```

The temporary adapter and raw responses were lost when the execution workspace reset; they are not included or reconstructed here. This records the observed run and settings, not a byte-reproducible artifact. The command requires an independently recreated compatible local adapter. To rerun the original intended model instead, use the documented Ollama workflow in [README.md](README.md).

Recorded fixture SHA-256: cases.json `e17fab40c190071bea862662e0b461ba77bd0a8bf2192442ebeb04d30c633cf0`; gold.json `da115bd2e77cc05b8a931274a708f0eaa8b27646a273b1ac4a730bfd33d435c8`; review.py `6062aaa28224a443339e5549420b42cdd5ff2547b0a555ee33bce8c02f5c210a`.

No tariff terms, approval mechanism, scenarios, or published results were changed by this diagnostic.
