# Blue AI Robot System 🤖

[![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Version](https://img.shields.io/badge/version-12.0.0-green.svg)](https://github.com/alevant1905/blue-ai-robot-system)

A trio of **local, private AI robot companions** — **Blue**, **Hexia**, and **Casper** — that you can chat with and that drive real physical robot heads. Blue and Hexia can also hold steerable conversations *with each other*. Built on a modular assistant platform with calendar, email, smart‑home, document, and recognition tools. Everything runs on your own machine — the language model, their memory, and your documents never leave the house.

## 🤖 Blue, Hexia & Casper — three robots, one home

The system runs **three AI companions on the same computer**:

- **Blue** — calm, curious, and thoughtful; the original companion.
- **Hexia** — Blue's playful, witty friend (an Ohbot **Xyloh** head).
- **Casper** — the compact newcomer, embodied by an Ohbot **Picoh** with three servos, LED-matrix eyes, and a coloured base light.

Each robot:

- has its **own personality, voice, and conversation history**, while **sharing** the household facts and the document library;
- can drive its **own physical robot head** over USB — calibrated lip‑sync, expressions, and lifelike idle motion (three boards can run at once, pinned by USB serial number and driver type so each robot keeps its own face);
- works fully in the browser even with **no head connected** (head actions become graceful no‑ops until a board is assigned).

### 🎭 Duet mode — let them talk to each other

Open **`/duet`** and Blue and Hexia hold a spoken, turn‑by‑turn conversation, each in its own voice and moving its own head. You direct it:

- **Topic** — what they discuss.
- **Link** — paste a URL to a **web article or YouTube video** and they discuss what it actually says (article text / video transcript is fetched once, and each turn is grounded in the part most relevant to what was just said).
- **Role / perspective** (per robot) — give each a stance to argue or a character to play, for a real debate.
- **Tone** (per robot) — e.g. *dry and sardonic*, *bubbly and dramatic*.
- **Slang / dialect** (per robot) — e.g. *1920s gangster slang*, *Gen Z slang*.
- **Library sources** (per robot) — tick which documents **each** robot draws on, so they reason from **different** sources and reach genuinely different conclusions (grounded in your library via local RAG).
- **Length** — a set number of turns, or a bounded open-ended run that continues only into a genuinely distinct branch and stops after at most three completed inquiries.

The duet speakers are the **same Blue and Hexia as in chat**: each turn carries the household facts (who everyone is), the current date, your explicit “remember this” notes, and memories relevant to the topic — so they speak as themselves, not as blank stage actors.

### 🎙️ Panel mode — speak with all three

Open **`/panel`** for one human-led conversation with Blue, Hexia, and Casper. Call a robot by name to give them the floor; a name-only call keeps that robot listening for your next sentence. You can also address several robots in one utterance or say **“everyone”** to hear from all three.

- **Blue** acknowledges his name with green eyes and one nod.
- **Casper** acknowledges with a green base light and one nod.
- **Hexia** acknowledges with one nod.
- Every panel turn includes the same complete transcript, so all three know what Alex and the other robots just heard and said.
- Add a topic plus up to four shared websites or PDFs, and set a separate role, slang/register, and library reading list for each robot.
- Use continuous browser speech recognition or type into the shared composer; replies use each robot's saved voice and physical head lip-sync.
- Tick **continuous discussion** and the three of them talk it out on their own: a running order that keeps nobody twice in a row and nobody left out, with each turn answering the topic and the point the last speaker actually made. **Opens with** names who starts, or leaves it to the order. Say something at any moment — your line cuts the current turn short, joins the transcript, and the discussion carries on from it. **Pause discussion** holds them between turns without losing the running order (you can still ask them things while it is held); "Stop talking" ends it, and ticking the box again starts a fresh one.
- Add a website or PDF **in the middle of a discussion** and the next robot to speak has actually read it: any turn already prepared against the old state is thrown away, and that one turn is told to say what the document claims and whether it supports or undercuts the position being argued. After that it is simply part of what the panel is working from. **Pause between turns** sets the gap from 0 to 8 seconds and can be dragged while they are talking — the change lands on the very next pause. The next robot's turn is prepared *while* the current one is speaking, so replies land on the beat instead of leaving a generation-long hole; a turn prepared against a conversation Alex has since interrupted is thrown away rather than spoken.

### 🧠 Memory & library

- **Shared world, own self** — all three robots know the household (names, schedule, the document library), but each keeps its own evolving self‑profile and chat history.
- **Document library + RAG** — drop files in and they're indexed for semantic search; chat and duet can ground their answers in them.
- **Per-robot continuity** — Blue, Hexia, and Casper each carry an auditable episode journal, bounded attentional state, ordered reflection, and a persistent self-revising workspace (the j-space). Owner consoles with correction/deletion/reset controls live at `/continuity/blue`, `/continuity/hexia`, and `/continuity/casper`.
- **Comedic Banter** — give all three robots one topic and they rotate through a collaborative comedy set, heightening one another's jokes and landing callbacks with their own voices and physical expressions.

### 💾 Backups

`scripts/backup_blue.py` saves the robots' memory into one zip: every database under `data/` (copied safely while the server runs, then integrity-checked), the profiles and settings, the face reference photos and the library index. Secrets, ChromaDB (it can be rebuilt), the documents and camera captures are left out.

- **Where:** the folders listed in `data/backup_config.json`, each with its own retention (newest per day for N days, first of each month for M months). A run that finds a damaged database or file deletes no older backups.
- **When:** a Windows scheduled task, "Blue nightly memory backup", runs it at 3:30 every night, or as soon as the PC is next on.
- **Did it work?** `python run.py` prints the last backup's date at start-up and warns when it is old or had a problem; details are in `data/last_backup.json` and `data/logs/backup.log`.
- **Restore** (with Blue stopped): `python scripts/backup_blue.py --verify <zip>`, unzip, and copy the files back to the same paths. `--list` shows what is kept where.

### 🧪 Tests before every push

`python scripts/run_tests.py` runs the whole suite (about 3,700 tests, under a minute in parallel). None of them can act on the house: tools are stubbed before anything runs.

`python scripts/install_git_hooks.py` turns on a pre-push check for this clone: every `git push` runs the suite first and stops if anything fails. Pushes that only delete a branch or tag skip it.

### 🖥️ Web interfaces

All reachable from the home hub at `http://localhost:5000/`:

| Page | What it's for |
|------|----------------|
| `/chat` · `/hexia` · `/casper` | Chat with Blue / Hexia / Casper (text + voice, image & file sharing). Every conversation is kept as a transcript and listed down the left side — reopen one to read it or carry on (on a phone, tap **Conversations**) |
| `/panel` | Human-led conversation with all three — name routing, acknowledgements, shared hearing, roles, slang, websites/PDFs, and per-robot library sources |
| `/duet` | Blue & Hexia converse — topic, link (article/YouTube), roles, tone, slang, per‑robot sources |
| `/banter` | Blue, Hexia & Casper riff together on a topic in Comedic Banter mode |
| `/head` · `/head/hexia` · `/head/casper` | Calibrate each robot's motion, expressions and lip‑sync |
| `/heads` | Detect and assign each Ohbot/Picoh board (by USB serial and driver) |
| `/documents` | The shared document library they read and search |
| `/calendar` · `/contacts` · `/visual` · `/perspective` | Reminders, address book, recognised faces/places, worldview |

> Physical heads use [Ohbot](https://www.ohbot.co.uk/) hardware over USB. Blue and Hexia use the `ohbot` Python library; Casper uses the distinct `picoh` library. Close either desktop app so the server can use the serial port. The former `/pico` URLs remain as compatibility aliases.

## 🌟 Features

Blue AI Robot System is a modular, extensible platform that provides:

### 🎯 Personal Management
- **Calendar & Events** - Full event management with conflict detection
- **Contact Management** - Comprehensive contact database with birthday tracking
- **Habit Tracking** - Build streaks and achieve goals
- **Notes & Tasks** - Organize thoughts and to-dos
- **Timers & Reminders** - Never miss important moments

### 📧 Email & Communication
- **Gmail Integration** - Read, send, reply with smart features
- **Email Templates** - Reusable templates with variables
- **Email Scheduling** - Send emails at the perfect time
- **Smart Filters** - Automatic email organization
- **Quick Replies** - One-word triggers for responses

### 🏠 Smart Home
- **Philips Hue Control** - Full lighting control
- **Mood Presets** - Pre-configured scenes
- **Location Management** - Save and track favorite places
- **Automation Routines** - Chain multiple actions together

### 🎵 Entertainment
- **YouTube Music** - Play and control music
- **Media Library** - Manage podcasts and audiobooks
- **Music Visualizer** - Visual feedback for playback

### 🤖 AI & Recognition
- **Face Recognition** - Identify people in photos
- **Place Recognition** - Remember locations
- **Vision System** - Camera integration
- **Natural Language** - Conversational interface

### 🌤️ Information
- **Weather Forecasting** - 16-day forecasts with suggestions
- **Web Search** - Integrated search capabilities
- **Document Management** - RAG-based document search

### 🎓 Scholarly Research
- **Academic Journal Search** - Peer-reviewed literature via OpenAlex, Crossref, and Omni (the Wilfrid Laurier University library's discovery system)
- **Paper Lookup** - DOI/title lookup with abstracts, citation counts, and APA citations
- **Full-Text Reading** - Blue fetches and reads articles: legal open-access copies via Unpaywall, or licensed copies through the Laurier library proxy using your library account (one article at a time, on demand)
- **Save to Library** - Fetched papers can be dropped into Blue's document library (`Papers/`) and indexed for RAG citation later

### ⚙️ System Control
- **Clipboard Management** - Copy/paste automation
- **Screenshots** - Capture and manage screenshots
- **Application Launching** - Voice-controlled app opening
- **Volume Control** - System audio management

## 🚀 Quick Start

### Prerequisites

```bash
# Python 3.8 or higher
python --version

# pip package manager
pip --version
```

### Installation

1. **Clone the repository:**
```bash
git clone https://github.com/alevant1905/blue-ai-robot-system.git
cd blue-ai-robot-system
```

2. **Install dependencies:**
```bash
pip install -r requirements.txt
```

3. **Configure services (optional):**
```bash
# Gmail (for email features)
# Place gmail_credentials.json in project root

# Philips Hue (for smart lights)
# Edit hue_config.json with your bridge IP and username

# YouTube Music (for music features)
pip install ytmusicapi
```

4. **Run Blue:**
```bash
python run.py
```

## 📖 Usage

### Basic Commands

```python
# Via Python API
from blue import tools

# Send an email using template
template = tools.create_template_cmd(
    name="Meeting Request",
    subject="Let's meet about {topic}",
    body="Hi {name}, ..."
)

# Track a habit
tools.create_habit_cmd(
    name="Morning Meditation",
    description="10 minutes of mindfulness",
    frequency="daily"
)

# Schedule an event
tools.create_event_cmd(
    title="Team Meeting",
    start_time="tomorrow at 2pm",
    duration_minutes=60
)
```

### Voice Commands

Blue understands natural language:

- "What's the weather forecast for this week?"
- "Schedule email to John for tomorrow at 9am"
- "I completed my workout"
- "Show my contacts"
- "Run good morning routine"
- "Create an event for Friday at 3pm"

### Neural robot voices

The voice picker on `/chat`, `/hexia`, and `/casper` combines two sources:

- **Neural voices** are generated by the server through Microsoft Edge's online
  speech service. The catalog is shared across devices, and Blue, Hexia, and
  Casper each keep a server-side selection in `data/voices.json`.
- **Device voices** use the browser's built-in speech engine and remain
  available as an offline fallback.

Neural playback continues to drive the selected robot's jaw/lips and supports
the same Stop/Escape interruption as device speech. The `/duet` voice selectors
use the same saved Blue and Hexia choices.

## 🏗️ Architecture

```
blue-ai-robot-system/
├── blue/                      # Core package
│   ├── __init__.py           # Package exports
│   ├── utils.py              # Utility functions
│   ├── memory.py             # Memory & facts system
│   ├── llm.py                # LLM client
│   ├── tool_selector/        # Intent detection (package)
│   │   ├── selector.py       # ImprovedToolSelector
│   │   └── detectors/        # Per-domain intent detectors
│   └── tools/                # Tool implementations
│       ├── calendar.py       # Calendar & events
│       ├── contacts.py       # Contact management
│       ├── habits.py         # Habit tracking
│       ├── gmail.py          # Gmail integration
│       ├── gmail_enhanced.py # Advanced Gmail features
│       ├── weather.py        # Weather forecasting
│       ├── automation.py     # Routines & automation
│       ├── media_library.py  # Podcast management
│       ├── locations.py      # Place management
│       ├── music.py          # Music playback
│       ├── lights.py         # Smart home control
│       ├── vision.py         # Camera & vision
│       ├── recognition.py    # Face/place recognition
│       ├── documents.py      # Document management
│       ├── web.py            # Web search
│       ├── notes.py          # Notes & tasks
│       ├── timers.py         # Timers & reminders
│       ├── system.py         # System control
│       └── utilities.py      # Misc utilities
├── data/                     # SQLite databases
├── run.py                    # Main entry point
├── bluetools.py              # Legacy compatibility
├── requirements.txt          # Python dependencies
└── config.py                 # Configuration

```

## 📊 Database Schema

Blue uses SQLite for persistent storage:

| Database | Purpose |
|----------|---------|
| `blue.db` | Core facts and memory |
| `calendar.db` | Events and schedules |
| `contacts.db` | Contact information |
| `habits.db` | Habit tracking data |
| `gmail_enhanced.db` | Email templates & filters |
| `weather_cache.db` | Weather data cache |
| `automation.db` | Routines and automations |
| `media_library.db` | Podcasts and media |
| `locations.db` | Saved places |
| `notes.db` | Notes and tasks |
| `timers.db` | Timers and reminders |
| `recognition.db` | Face/place recognition data |
| `data/chat_transcripts.db` | Chat-page conversation transcripts (the chat sidebar) |

## 🛠️ Configuration

### Environment Variables

```bash
# LLM Configuration
export LM_STUDIO_URL="http://localhost:1234/v1/chat/completions"
export LM_STUDIO_MODEL="your-model-name"
# Chat uses whatever model LM Studio has loaded. Only these (comma-separated
# LM Studio ids) are asked to think before a real question; any other answers
# without thinking, so its reasoning can't use up the reply. "" = never think.
export BLUE_THINKING_MODELS="qwen/qwen3.8-27b"
export BLUE_THINKING_EFFORT="low"   # how much a listed model thinks: low, medium or high

# Gmail
export GMAIL_USER_EMAIL="your.email@gmail.com"

# Scholarly research (all optional — defaults target Wilfrid Laurier University)
export WLU_PROXY_PREFIX="https://libproxy.wlu.ca/login?url="  # library off-campus proxy
export OMNI_HOST="ocul-wlu.primo.exlibrisgroup.com"           # Omni/Primo VE discovery host
export OMNI_VID="01OCUL_WLU:WLU_DEF"                          # Primo view ID
export OMNI_INST="01OCUL_WLU"                                 # Primo institution code
export OMNI_SCOPE="MyInst_and_CI"                             # search profile scope
export UNPAYWALL_EMAIL="your.email@gmail.com"                 # polite-pool contact for OpenAlex/Crossref/Unpaywall

# Database Locations (optional)
export BLUE_CALENDAR_DB="path/to/calendar.db"
export BLUE_CONTACTS_DB="path/to/contacts.db"
export BLUE_TRANSCRIPTS_DB="path/to/chat_transcripts.db"
# ... etc
```

### Gmail Setup

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create a new project
3. Enable Gmail API
4. Create OAuth 2.0 credentials
5. Download as `gmail_credentials.json`
6. Place in project root
7. Run Blue - it will prompt for authorization

### Laurier Library Setup (full-text access)

Searching journals needs no setup. To let Blue *read* licensed full text
through the library proxy, give it your library sign-in — it stays on your
machine (`wlu_credentials.json` is gitignored) and is used one article at a
time, on demand.

**Easiest way — run the interactive setup:**
```bash
python setup_library.py
```
It asks for your sign-in, writes the credentials file for you, and tests
the login immediately.

**Or set it up by hand:**

1. Create `wlu_credentials.json` in the project root:
```json
{
  "user": "your Laurier username",
  "pass": "your password"
}
```
2. If your library login goes through campus single-sign-on with Duo MFA,
   a password alone can't get through. Sign in once in your browser at
   https://libproxy.wlu.ca/login, copy the `ezproxy` cookie value
   (DevTools → Application → Cookies), and use that instead:
```json
{
  "cookie": "ezproxy=PASTE_VALUE_HERE"
}
```
3. Env vars `WLU_LIBRARY_USER` / `WLU_LIBRARY_PASS` / `WLU_PROXY_COOKIE`
   override the file.

Blue fetches single articles you ask about — it does not bulk-download,
which the library's database licenses prohibit.

### Philips Hue Setup

1. Find your bridge IP address
2. Press the bridge button
3. Run Blue's Hue discovery
4. Save credentials to `hue_config.json`

## 📚 Documentation

- **[Enhancements Guide](ENHANCEMENTS.md)** - Complete feature documentation
- **[Gmail Enhanced](GMAIL_ENHANCEMENTS.md)** - Advanced email features
- **[Latest Updates](LATEST_UPDATES.md)** - Recent changes and new features
- **[API Reference](docs/)** - Detailed API documentation

## 🤝 Contributing

Contributions are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) for details.

### Development Setup

```bash
# Install development dependencies
pip install -r requirements.txt
pip install pytest black mypy

# Run tests
pytest

# Format code
black blue/

# Type checking
mypy blue/
```

## 🗺️ Roadmap

### Planned Features

- [ ] Multi-language support
- [ ] Voice input/output
- [ ] Mobile app companion
- [ ] Cloud sync
- [ ] Plugin marketplace
- [ ] AI-powered email composition
- [ ] Advanced automation builder UI
- [ ] Integration with more smart home platforms
- [ ] Shared calendars and collaboration
- [ ] Export/import functionality

## 🐛 Troubleshooting

### Common Issues

**Import Errors:**
```bash
# Ensure all dependencies are installed
pip install -r requirements.txt --upgrade
```

**Gmail Not Working:**
```bash
# Delete old token and reauthorize
rm gmail_token.pickle
python run.py
```

**Database Errors:**
```bash
# Create data directory
mkdir -p data

# Check permissions
chmod 755 data
```

## 📜 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## 🙏 Acknowledgments

- **LM Studio** - Local LLM inference
- **Google APIs** - Gmail integration
- **Philips Hue** - Smart lighting
- **Open-Meteo** - Weather data
- **ytmusicapi** - YouTube Music integration

## 📞 Support

- **Issues:** [GitHub Issues](https://github.com/alevant1905/blue-ai-robot-system/issues)
- **Discussions:** [GitHub Discussions](https://github.com/alevant1905/blue-ai-robot-system/discussions)
- **Documentation:** [Wiki](https://github.com/alevant1905/blue-ai-robot-system/wiki)

## 📈 Stats

- **17+** Tool categories
- **100+** Features
- **8** New tools in latest release
- **~7,000** Lines of code
- **12** SQLite databases
- **Save ~7 hours/week** with automation features

## 🌟 Star History

[![Star History Chart](https://api.star-history.com/svg?repos=alevant1905/blue-ai-robot-system&type=Date)](https://star-history.com/#alevant1905/blue-ai-robot-system&Date)

## 🔖 Version History

### v12.5.0 (2026-06-11) - See through his eyes + phone-friendly chat
- **Live camera preview in chat**: a camera button opens a window showing exactly what the robot sees *right now* (MJPEG stream), with **pan/tilt arrows that move the camera's own lens window** (BRIO digital PTZ — panning auto-zooms to 2× first, since the window only exists when zoomed) **and live zoom** — line up the shot, then just ask "what do you see?" and the capture is exactly the previewed view (the capture reuses the preview's camera, so nothing fights over the device; it auto-releases ~12s after closing). The head stays still — turn it by asking in chat ("look left")
- Captures taken while the preview is open are also **instant** (no sensor warm-up)
- **Mobile chat overhaul** (`/chat`, `/hexia` on iPhone): the input bar reflows — icon buttons on their own row, full-width message box + Send below; 16px input font (no more iOS auto-zoom on tap); the nav links became a swipeable row; safe-area padding above the home bar; wider message bubbles

### v12.4.1 (2026-06-10) - "Stop" actually stops him
- Saying **"stop" while Blue talks** now interrupts him in ~half a second: the browser's own speech recognition runs for the whole time he speaks (interim results), instead of waiting for recorded clips to round-trip through Whisper
- The Whisper barge-in path stays as the offline/fallback layer and got fixed too: it **kept listening while a clip was being transcribed** (it used to go deaf for seconds at a time — which is why "stop" was usually missed), and clips are shorter for faster verdicts
- Two guaranteed manual outs: **tap the "Speaking…" pill** or press **Escape**

### v12.4.0 (2026-06-10) - Camera control: pan, tilt & zoom
- **Real pan/tilt**: `capture_camera` takes a `look` direction (left/right/up/down/center) and physically turns the robot's head via the Ohbot motors before the shot — "what's to your left?" aims the head, then captures (skipped gracefully when the head isn't connected)
- **Zoom**: 1–4× set **in the camera before capture** (the Logitech BRIO's own zoom, via DirectShow — real sensor detail, not upscaling) for centered zooms; off-center `zoom_region` anchors (left/right/top/bottom/corners) use a digital crop instead, and digital is the automatic fallback on cameras without hardware zoom. Every capture also resets the camera's zoom/pan/tilt to neutral first (a leftover pan was silently skewing photos)
- Phrasings like "look up and tell me what you see", "take a closer look at the top", "zoom way in" are detected and converted to aim/zoom parameters automatically; the model can also set them itself (e.g. zooming in on detail it couldn't make out in the previous capture)
- The capture result tells the robot how the view was aimed/zoomed so it describes the right part of the room

### v12.3.0 (2026-06-10) - Better memories & visual memories
- **Duplicate memories eliminated**: memory ids and the periodic merge are now case/whitespace-insensitive, and identical facts stored under synonym subjects ('dog name'/'pet name'/'puppy' → Nori) are merged — one-time cleanup removed 21 duplicates from the live store and their stale vectors
- **Memories are dated**: every recalled memory carries an age tag (`[event, from 8 days ago]`) and the robots are told that "today/tomorrow" inside a memory refers to when it was remembered — no more treating a weeks-old "swimming class today at 5" as happening now
- **Visual memory in conversation**: mentioning a person or place the camera knows injects a `<visual_memory>` block (relationship, when last seen on camera, how often) into chat **and** duet — "have you seen Stella today?" gets a real answer without a fresh camera turn
- **Per-robot visual continuity**: camera observations record `observer=blue|hexia`; deterministic SFace matches, confidence, and canonical names flow into that robot's J-space and recognition history, while the household appearance/reference gallery remains shared. Legacy observations with no observer stay auditable but are never presented as either robot's first-person sight.
- **"When did you last see X?"** now routes to `recall_visual_memory` with the name as the search query (instead of taking a new photo or guessing)
- **Sighting capture is sturdier**: camera observations match people by first name with word boundaries, so "Stella" in a scene description updates the right person's last-seen

### v12.2.0 (2026-06-10) - Duet: same robots as chat
- Duet speakers now carry their **chat identity**: ground-truth household facts (who everyone is), the current date, Alex's explicit "remember this" notes, and **memories semantically relevant** to the topic and the last turns
- They're told Alex isn't in the conversation but that everything they remember is real — so they reference the household naturally instead of acting like blank stage characters

### v12.1.1 (2026-06-10) - Chat: "yes" no longer loses the thread
- Replying **"yes" / "sure" / "go ahead"** to Blue or Hexia's own offer ("Want me to dig deeper?") now actually continues the thread instead of getting a fresh "Hey! What's on your mind?"
- Root cause #1: the token-budget trimmer could silently drop the **entire** conversation (system prompt + tool schemas alone exceed the budget); it now always protects the last two exchanges
- Root cause #2: the anti-repetition list framed the robot's recent answers as banned content; short accept/decline replies now drop that list and get pinned to the offer the robot just made
- Hexia's system prompt no longer opens with "You are Blue"

### v12.1.0 (2026-06-10) - Duet: Discuss a Link
- Duet can now **discuss a pasted URL** — a web article (readable text extracted) or a **YouTube video** (captions fetched as a transcript)
- The link is fetched **once** and cached; every turn is grounded in the lede plus the slice most relevant to the last exchange, so long pages and videos work
- The page confirms what they "read/watched" (with the real title) before the first turn, and reports unusable links (no captions, paywall, dead URL) instead of starting blind
- A bare URL typed into the topic box is treated as the link
- Grounding is woven in **naturally** — they discuss what the video / article / their reading *says* instead of announcing "the transcript", "the text" or "the sources" (works are named only when it helps)

### v12.0.0 (2026-06-09) - Two Robots & Duet Mode
- Added **Hexia**, a second AI robot with her own persona, voice, head and chat page (`/hexia`)
- **Multi-board head control** — Blue and Hexia drive separate Ohbot heads at the same time, pinned by USB serial number
- Added **Duet mode** (`/duet`) — Blue & Hexia converse with per-robot **role/perspective, tone, slang, and library sources**, for a set number of turns or **until you stop**
- **Per-robot library grounding** in duet via local RAG (each robot can draw on different documents)
- Home **hub** linking every interface; per-robot head calibration (`/head/hexia`) and board setup (`/heads`)
- "Shared world, own self" memory: shared household facts + library, separate per-robot conversation history

### v11.0.0 (2025-12-10) - Gmail Enhanced
- Added email templates with variables
- Added email scheduling
- Added smart filters and auto-rules
- Added quick replies
- Added email categorization

### v10.0.0 (2025-12-10) - Personal Management
- Added location management
- Added contact management
- Added habit tracking with streaks

### v9.0.0 (2025-12-10) - Productivity Suite
- Added calendar & events
- Added weather forecasting
- Added automation routines
- Added media library

---

**Made with ❤️ by the Blue Robot Team**

*Turn your computer into an intelligent personal assistant*
