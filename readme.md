<div align="center">

<!-- animated hero -->
<img src="https://readme-typing-svg.demolab.com?font=Orbitron&weight=700&size=42&duration=3200&pause=900&color=00E5FF&center=true&vCenter=true&multiline=true&width=720&height=120&lines=K.C.+%C2%B7+Personal+AI;Hear.+See.+Act.+Remember." alt="K.C. typing animation" />

<br/>

<img src="https://img.shields.io/badge/K.C.-Personal%20AI%20Assistant-0a0a0a?style=for-the-badge&logo=ghost&logoColor=00E5FF" alt="K.C." />
<img src="https://img.shields.io/badge/Python-3.11%20%7C%203.12-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
<img src="https://img.shields.io/badge/Platform-macOS%20%7C%20Windows%20%7C%20Linux-111111?style=for-the-badge&logo=apple&logoColor=00E5FF" alt="Platform" />
<img src="https://img.shields.io/badge/License-CC%20BY--NC%204.0-orange?style=for-the-badge" alt="License" />

<br/><br/>

**A JARVIS-style voice AI that hears, sees, and controls your computer.**  
Built & maintained by **[Kanhaiya Chauhan](https://github.com/KanhaiyaChauhan037)**

<br/>

```text
┌─────────────────────────────────────────────────────────┐
│  ● LIVE   K.C.  ·  JARVIS  ·  NOVA                      │
│                                                         │
│     ◉  listening…                                       │
│                                                         │
│  voice  ·  vision  ·  memory  ·  tools                  │
└─────────────────────────────────────────────────────────┘
```

</div>

---

## ✨ What is K.C.?

**K.C.** is your always-on desktop companion — talk naturally, drop files, control apps, and let it plan multi-step work for you.

It bridges **human intent** and **your OS**: screen awareness, document understanding, persistent memory, and an adaptive UI designed for flow — not clutter.

> Not just an assistant. An extension of your digital life.

---

## 🚀 Capabilities

<div align="center">

| | Feature | What you get |
|:---:|:---|:---|
| 🎙️ | **Real-time Voice** | Low-latency conversation in any language |
| 🖥️ | **System Control** | Launch apps, manage files, run commands |
| 🧩 | **Autonomous Tasks** | High-level planning for multi-step goals |
| 👁️ | **Visual Awareness** | Screen + webcam understanding |
| 🧠 | **Persistent Memory** | Remembers projects, prefs, context |
| ⌨️ | **Hybrid Input** | Voice ↔ keyboard, seamless switch |
| 📂 | **File Drop** | PDFs, code, images — analyze & act |
| 🔀 | **OpenRouter + Gemini** | Free-tier tools + live voice |

</div>

---

## 🆕 What's New

```diff
+ Advanced file uploads (PDF / code / images)
+ Adaptive, resizable transparent UI
+ Stronger macOS & Linux stability
+ Faster tool-calling (~40% snappier)
+ OpenRouter free-tier for selected modules
```

---

## ⚡ Quick Start

<details open>
<summary><b>Install & run</b></summary>

<br/>

```bash
# 1. Enter project
cd Agent

# 2. First-time setup only
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install
cp config/api_keys.example.json config/api_keys.json
# → add your Gemini + OpenRouter keys

# 3. Every time you open a new terminal
source .venv/bin/activate

# 4. Run
python main.py
```

In **Cursor**, after opening this folder, a new terminal already puts `.venv` on your PATH — so you can run:

```bash
python main.py
```

</details>

> ⚠️ Some OS-specific packages aren’t in `requirements.txt`. If you hit `ModuleNotFoundError`, install that package with `pip install <name>`.

---

## 📋 Requirements

| | |
|:---|:---|
| **OS** | Windows 10/11 · macOS · Linux |
| **Python** | 3.11 or 3.12 |
| **Mic** | Required for voice |
| **Keys** | Gemini API + OpenRouter API (free tiers work) |

Get keys:
- [Google AI Studio (Gemini)](https://aistudio.google.com/apikey)
- [OpenRouter](https://openrouter.ai/keys)

---

## 🏗️ Project Layout

```text
Agent/
├── main.py              # entry + live session
├── ui.py                # adaptive HUD / animation UI
├── or_client.py         # OpenRouter client
├── actions/             # tools (apps, files, web, jobs…)
├── agent/               # planner + recovery
├── core/                # system prompts
├── config/              # api_keys (local only)
└── memory/              # long-term memory (local only)
```

---

## 💼 Job Application Agent

Built into the existing `job_agent` tool (see `docs/JOB_APPLICATION_AGENT.md`).

- Resume intelligence + versioned copies  
- Portal search (LinkedIn **manual-assisted**; others assistive)  
- Match scores, application prep, **human approval before submit**  
- Dedicated Playwright browser profile (not your personal Chrome)  

```bash
cp memory/jobs/prefs.example.json memory/jobs/prefs.json
# voice: "analyse my resume" / "find React Native jobs" / "prepare application"
```

## 🔐 Privacy

API keys and personal memory stay **local**.  
`config/api_keys.json`, resume data, job browser profile, and memory files are **gitignored** — never commit them.

---

## 📜 License

Personal & non-commercial use only.  

---

<div align="center">

### Built with focus by

**[Kanhaiya Chauhan](https://github.com/KanhaiyaChauhan037)**

<img src="https://readme-typing-svg.demolab.com?font=Fira+Code&size=18&duration=2800&pause=1200&color=7DF9FF&center=true&vCenter=true&width=480&lines=K.C.+online.;JARVIS+%C2%B7+NOVA+ready.;Your+desktop.+Your+rules." alt="footer animation" />

<br/>

[![GitHub](https://img.shields.io/badge/GitHub-KanhaiyaChauhan037-181717?style=for-the-badge&logo=github)](https://github.com/KanhaiyaChauhan037)

<br/>

<img src="https://komarev.com/ghpvc/?username=KanhaiyaChauhan037&label=Profile%20views&color=00e5ff&style=flat-square" alt="views" />

</div>
