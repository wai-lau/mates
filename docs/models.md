# Models tried for local coding

Measured on this machine (RTX 5070 Ti + GTX 1660, 39 GB RAM), 2026-11-10,
Ollama 0.40.16, 8-bit KV cache, model spread across both GPUs, one worker. The
table below is that first round (64K context then); the live setup is 4-bit at
128K, in the sections at the end.

- **Output tok/s:** generation speed, thinking included (MTP drafts already
  counted).
- **Prompt tok/s:** how fast it reads its input.
- Each speed sample generated only 64 tokens after a long prompt, so treat
  small differences as noise.
- **The probe** is the same small task for every model: fix two bugs in a tiny
  Python module, run in the mates worker sandbox through Claude Code, then
  checked by a blind second Qwen and a rerun of the test.

## Current pick

**`qwen4-35b-a3b-heretic:iq4xs`** (since 2026-12-11), 128K context with a 4-bit context cache.

- Source: aimeri's uncensored (Heretic) Qwen4-35B-A3B, quant `IQ4_XS` (28.9 GB); Modelfile in
  `ollama/`, with the official library's tool-call renderer and parser.
- A mixture of experts with about 3B active weights: 12.6 GB sits on the cards and about 11 GB in
  RAM, so a new server refuses to start under 12 GB of available RAM (`QWEN_MIN_RAM_MB`).
- Chosen over the 27B turbo for speed: 4-6 times faster writing at the same recall, measured
  under normal load (section "Qwen4-35B-A3B against the 27B turbo" below).
- Runs on 3 CPU threads: the Modelfile sets none, and the server picks 3 on this 6-CPU WSL
  (`n_threads` in `serve.log`). The 27B turbo's Modelfile sets 4.
- Uncensored, so it may answer anything; every request goes to local Ollama.

### Before: the 27B turbo (2026-11-10 to 2026-12-11)

**`qwen3.8-27b-turbo-heretic:mtp-iq4xs`**, 128K context with a 4-bit context cache (64K, 8-bit until 2026-11-30, then 96K until 2026-12-01; tests below).

- Source: DavidAU's merge "Qwen3.8-27B-TURBO-Fable-Cold-Fusion-735-882-Heretic-Uncensored-NEO-CODER-MAX", quant `MTP-IQ4_XS` (17.03 GB).
- Uncensored (abliterated with Heretic) and partly trained on Claude Opus outputs, so it may
  claim to be Claude. It isn't: every request goes to local Ollama.
- Chosen by Wai for its much shorter thinking. Measured: 40% fewer output tokens than stock Qwen3.8 on the probe.

## Measurements

The first round, 2026-11-10. Of these rows only the turbo model is still installed.

| Model (Ollama name) | File | Context | On CPU | Output tok/s | Prompt tok/s | Probe |
|---|---|---|---|---|---|---|
| `qwen3.8:27b` (library Q4) | 17 GB | 32K | 5.3 GB | 2.1 | 567 | not run |
| `qwen3.8:27b` (library Q4) | 17 GB | 64K | 7.6 GB | 1.5 | 435 | not run |
| `qwen3.8:27b`, spread + q8 KV | 17 GB | 32K | 4.3 GB | 11.4 | 615 | not run |
| `qwen3.8-mates` (unsloth UD-IQ4_XS, text-only) | 14.25 GB | 32K | 0 | 10.6 | 77 (cold) | |
| `qwen3.8-mates` | 14.25 GB | **64K** | **0** | **19.9** | 161 | pass, 107 s, 2,243 output tokens |
| `qwen3.8-mates` | 14.25 GB | 128K | 1.9 GB | 8.5 | 144 | |
| `qwen3.8-mates`, two workers | 14.25 GB | 32K | 0 | 0.5 | 165 | |
| `qwen3.6:35b-a3b` (MoE, library Q4_K_M) | 21.7 GB | 32K | experts in RAM | 35.5 | 330 | |
| `qwen3.6:35b-a3b` | 21.7 GB | 64K | experts in RAM | 33.9 | 319 | |
| `qwen3.6:35b-a3b` | 21.7 GB | 128K | experts in RAM | 41.1 | 802 | pass, 66 s |
| `qwen3.8-27b-turbo-heretic:mtp-iq4xs` | 17.03 GB | 32K | 1.2 GB | 14.4 | 490 | |
| `qwen3.8-27b-turbo-heretic:mtp-iq4xs` | 17.03 GB | **64K** | 3.3 GB | 8.8 | 729 | pass, 87 s, 1,340 output tokens |

Notes:
- **MoE vs dense.** Ollama places the experts of Qwen3.6-35B-A3B in RAM
  automatically, and with only ~3B parameters active per token it stays fast
  at every context. A dense 27B model halves its speed with even 2 GB spilled.
- **The TURBO model's MTP heads work** in Ollama: 65% of drafted tokens
  accepted, about 3.5 per step.
- **Two workers at once on one dense model is unusable here** (0.4-0.5 tok/s each).
- **Smaller TURBO quant:** `LOW-MTP-IQ4_XS` (15.31 GB) should spill much less
  at 64K. Not yet tried.
- **Claude Code's own system prompt is about 12K tokens.** That is 15-80 s of
  reading at the start of every new session, depending on the model.

## Rebuilding a model

The Modelfiles of the two installed models are in `ollama/`. The retired ones (`qwen3.8-mates`,
`qwen3.6:35b-a3b` text-only) are in the local `.archaeology/ollama/`.

- **Library models:** `ollama pull <name>`.
- **A GGUF from Hugging Face:**
  1. Ollama rejects long repo names, so download the file directly:
     `curl -fL -o file.gguf https://huggingface.co/<repo>/resolve/main/<file>.gguf`
  2. Point the `FROM` line of the Modelfile at that file. Keep Ollama's own
     renderer lines, as in the Modelfile for that family in `ollama/`: `RENDERER qwen4` and
     `PARSER qwen4` for Qwen4; `TEMPLATE {{ .Prompt }}`, `RENDERER qwen3.8` (`qwen3.5` for
     Qwen3.6) and `PARSER qwen3.5` for the older ones. The GGUF's own Jinja template breaks
     Claude Code.
  3. Drop the vision projector (the second `FROM`) to save about 1 GB of GPU
     memory.
  4. Run `ollama create <name> -f ollama/<file>.Modelfile`.

## Benchmarks that led here

Vendor-reported unless noted.

| Model | Benchmark scores |
|---|---|
| Qwen3.8-27B | LiveCodeBench v6 90.3, SWE-bench Pro 61.7, Terminal-Bench 2.1 73.0 |
| Qwen3.6-35B-A3B | SWE-bench Verified 73.4 |
| Qwen3.6-27B | SWE-bench Verified 77.2 |
| gpt-oss-20b (the old default) | LiveCodeBench 77.7 (Artificial Analysis) |
| TURBO merge | ARC-C 735, ARC-E 882 (fine-tuner's own claims; not a coding benchmark) |

## Context cache precision (2026-11-30)

43% of Qwen tasks (17 of 40) had run out of context and been compressed. The owner asked
whether lower precision could buy a bigger context; the rule was to switch only if recall held.
Probe: 12 facts ("the access code for NAME is NNNN") spread through a long filler prompt, all
asked back; same seed each run. Runs back to back on a quiet CPU unless marked.

| Cache, context | Prompt | Recalled | Prompt tokens/s | Generation tokens/s | Layers on GPU |
|---|---|---|---|---|---|
| 8-bit, 64K (old) | 41.5K | 12/12 | 717 | 10.8 | 56 of 66 |
| 4-bit, 96K (new) | 41.5K | 12/12 | 746 | 11.8 | 57 of 66 |
| 4-bit, 128K (busy CPU) | 41.5K | 12/12 | 419 | 4.5 | 54 of 66 |
| 4-bit, 128K (busy CPU) | 82.8K | 12/12 | 366 | 5.7 | 54 of 66 |

For comparison, 8-bit at 64K on the same busy CPU generated 6.7 tokens/s. Recall held
everywhere. 128K pushes 2 more layers onto the CPU and generates 15-33% slower; 96K keeps one
more layer on the GPU than before and is no slower, so 96K was chosen (128K since 2026-12-01,
below). The model's own `num_ctx` was updated through the system Ollama (`/api/create` from the
same model with `num_ctx` 98304), since OpenCode's OpenAI-style requests use the model's value.

## Leaving the desktop room (2026-12-01)

The owner asked for Qwen not to lag the computer: keep 1 GB free on the RTX 5070 Ti (it drives the
screens), use the GTX 1660 fully, and leave CPU for the desktop. A 20K-token prompt and 300 generated
tokens per run; "free" is the display card's free memory at its peak while generating.

| Margin left free (5070 Ti, 1660) | Threads | Generation tokens/s | Prompt tokens/s | Layers on GPU | Display card free |
|---|---|---|---|---|---|
| 1 GB, 1 GB (old default) | 6 | 6.6 | 783 | 57 of 66 | about 0.6 GB |
| 1 GB, 0 | 6 | 7.5 | 410 | 60 | about 0.5 GB |
| 1.5 GB, 0 (new) | 6 / 3 | 7.4 / 5.8 | 396 | 58 | 1.4 GB |
| 1.5 GB, 1 GB | 4 / 6 | 5.1 / 5.7 | 761 | 55 | 1.3 GB |
| 2 GB, 0 | 4 / 3 / 2 | 5.2 / 4.8 / 3.9 | 375 | 56 | 1.8 GB |

The margin is counted when the model loads; Windows' own use grows after that, so a 1 GB margin
left only about 0.5 GB free. 1.5 GB keeps about 1.4 GB. Filling the 1660 halves prompt reading (a
slow card, and prompt reading is compute-bound) but speeds generation, about even on a typical
turn. 4 threads keep about 95% of 6's speed (5.8 at 3) and leave 2 of the 6 physical cores free;
11 threads, first considered, would have taken nearly all of them. CPU pressure stayed under 2% in
every run. Settings: `LLAMA_ARG_FIT_TARGET=1536,1024` in `bin/qwen`, the model's `num_thread` 4. The 1660 margin went from 0 back to 1 GB the same day (owner decision: leave room for nicole): with 0, Hosaka's nicole (about 0.9 GB on the 1660) could not start again if Hosaka restarted after Qwen loaded. That is the "1.5 GB, 1 GB" row: prompt reading back to about 760 tokens/s, generation about 5.1-5.7, 55 layers on the GPUs.
Checked on the live server after the switch: 4 threads, 58 layers, 1,387 MB free on the display card.

## 128K (2026-12-01)

The owner asked for 128K again. Retested with today's settings (4-bit cache, 4 threads, 1.5 GB kept free on the
5070 Ti and 1 GB on the 1660 for nicole), CPU pressure under 10 %, the same 12-fact recall probe:

| Context | Prompt | Layers on GPU | Recall | Prompt tok/s | Generation tok/s |
|---|---|---|---|---|---|
| 96K | 53K tokens | 55 of 66 | 12/12 | 578 | 8.1 |
| 128K | 53K tokens | 52 of 66 | 12/12 | 505 | 7.0 |
| 128K | 75K tokens | 52 of 66 | 12/12 | 420 | 5.3 |

128K costs 3 layers and about 13 % speed at the same prompt length, for a third more room before OpenCode
compacts (compactions lose detail). Switched: `num_ctx` 131072 through `ollama create` from the same model,
and `QWEN_CTX` 131072 in `bin/qwen`. Back to 96K: the same two numbers, 98304.

Later that day the live server generated only 2.4 tokens/s. Windows had grown to 4.9 GB on the display
card (1.3 GB the day before) after the model loaded, and the fit is fixed at load, so the card overfilled.
Measured then, 128K (fewer layers on the card) ran 7.7 tokens/s and 96K only 3.0. Since then mates unloads
the model when the display card is under 400 MB free and no Qwen task is open (`loadguard.refit_if_squeezed`,
run by the idle-pane watcher and before each `mates send`), so the next load fits around what Windows uses.

## Room for subtitles on the GTX 1660 (2026-12-01)

warrz's `movie-subs` ran Whisper large-v3 on the RTX 5070 Ti; whenever it started a movie after Qwen had
loaded, it squeezed the card and Qwen fell to 0.4-3 tokens/s. The owner chose to move Whisper to the GTX
1660 (int8, about 2.5 GB) and have Qwen leave 4 GB free there (`LLAMA_ARG_FIT_TARGET=1536,4096`), knowing
it costs Qwen about 11 layers: 41 of 66 on the GPUs instead of 52, measured at load. Subtitles run any
time; Qwen is slower, but no longer squeezed.


## Qwen4-35B-A3B against the 27B turbo (2026-12-11)

Result: switched to the 4-bit build (owner decision, 2026-12-11).

Uncensored (heretic) Qwen4-35B-A3B builds from `aimeri/Qwen4-35B-A3B-heretic-uncensored-GGUF`,
fetched with curl, checked against the repo's sha256, and built into Ollama 0.40.22 with the
official library's `RENDERER qwen4` / `PARSER qwen4` and sampling (without them OpenCode's tool
calls break). Ollama's own `qwen4:35b-a3b` is 36 GB at 4-bit and was not tried. Each model ran
with the owner's usual apps open, mates' server settings (128K, q4_0 cache, 4 GB kept on the
1660) and a watchdog that stops the server under 2 GB free RAM; it never fired. WSL had 35 GB.
Coding probe: fix two bugs in a scratch repo through `qwen shell` + `opencode run`, then run its
test. Recall: 12 four-digit codes spread through filler, all asked back. Kit:
`.archaeology/model-test/` (local).

| Model | File | Probe | Recall 20K / 60K | Writes (tok/s) | Reads (tok/s) | Placement |
|---|---|---|---|---|---|---|
| Qwen3.8-27B turbo heretic (the pick until then) | 17 GB | pass, 194 s | 12/12, 12/12 | 3.5-5.0 | 254-326 | 42/66 layers on the cards |
| Qwen4 heretic IQ4_XS (4-bit) | 29 GB | pass, 212 s | 12/12, 12/12 | 21-22 | 457-838 | 12.6 GB cards, 11 GB RAM |
| Qwen4 heretic IQ2_M (2-bit) | 22 GB | pass, 197 s | 12/12, **1/12** | 18-78 | 165-3961 | all on the cards |

- The 4-bit build writes 4-6 times faster and reads 2-3 times faster with the same recall; the
  lowest free RAM during its run was 24.5 GB.
- The 2-bit build lost 11 of 12 facts at 60K: 2-bit is out.
- Probe times are mostly model load; the probe is a toy, so no real mates task was run yet.
- At 28 GB (before the cap went to 36) the 27B turbo wrote 2.2 tok/s and recalled 12/12.
