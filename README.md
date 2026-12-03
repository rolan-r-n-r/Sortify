<div align="center">

<img src="screenshots/Sortify.png" alt="Sortify Logo" width="200"/>

# 🗂️ Sortify

**Your Digital Life is Chaos. Let's Sort It Out. Literally.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/downloads/)
[![PyQt6](https://img.shields.io/badge/GUI-PyQt6-green.svg)](https://www.riverbankcomputing.com/software/pyqt/)

<img src="screenshots/Main_interface.png" alt="Sortify Main Interface" width="600"/>

[What Is This?](#-what-even-is-this) • [Features](#-the-cool-stuff) • [Install](#-lets-get-started) • [Use It](#-how-to-actually-use-this-thing) • [Help](#-when-things-go-wrong)

</div>

---

## ❓ What Even Is This?

Look, we've all been there. Your Downloads folder has 47 files named "IMG_1234.jpg", your Documents are full of "Untitled_final_FINAL_v3.docx", and you just spent 20 minutes looking for a bank statement from last week.

**Sortify is your AI-powered cleanup crew.** It's not just another file organizer—it actually *understands* what your files are about and sorts them intelligently. No more mindless "put all PDFs in one folder" nonsense.

### Why You'll Love It:
- 🧠 **Actually Smart**: Uses local AI and content inspection to understand file *content*, not just extensions
- 🔒 **Totally Private**: Everything runs on YOUR computer. Zero cloud, zero data collection, zero tracking
- 🎯 **Scary Accurate**: Distinguishes invoices, receipts, contracts, resumes, recipes, screenshots, and AI artwork
- 🛡️ **Safety First**: Full undo/redo history, interactive dry-run previews, crash-recovery intent journal, and quarantine trash
- 🤖 **Set & Forget**: Multi-folder real-time watchers and scheduled sorting in the background

---

## 🎨 The Cool Stuff

### 🧠 AI-Powered Magic
**No Joke, It Actually Reads Your Files:**
- Uses **Sentence Transformers** (`all-MiniLM-L6-v2`) or calibrated **TF-IDF / Naive Bayes** (`ai_model.json`) for local classification
- Extracts text from PDFs via **pypdf / PyPDF2**, Word docs via **python-docx**, and optional local OCR via **pytesseract**
- Detects AI-generated images (Midjourney, DALL-E, Stable Diffusion metadata and pixel/EXIF heuristics)
- Sub-sorts documents by content (`documents/invoices`, `documents/receipts`, `documents/contracts`, `documents/resumes`, `documents/recipes`)
- Analyzes image content using **Pillow** (dimensions, aspect ratio, EXIF, and dHash near-duplicate detection)
- **100% offline**—your files never leave your machine (uses cached local models without blocking startup)

### 🎯 Smart Categorization
**It Knows Your Mess Better Than You Do:**
- Automatically detects social media exports (WhatsApp, Instagram, Telegram, Facebook, YouTube)
- Identifies file types by content, custom priority rules (extension, size, regex, keywords), and filename patterns
- **Interactive Preview Dialog**: Review, toggle, or override per-file categories before execution; overrides feed back into progressive training (`user_feedback.json`)
- **Custom Destination Templates**: Organize into templates like `{Category}` or `{Category}/{Year}/{Month}`
- Natural language commands: `"Move all PDFs to Archive folder"`
- Customizable categories and priority rules via GUI Settings (`categories.json` / `config.json`)

### 🛡️ Enterprise-Grade Safety
**We Really Don't Want You to Lose Your Stuff:**
- **Full Undo/Redo System & Session Rollback**: SQLite WAL-backed history with single-file undo/redo and two-phase session rollback
- **Crash-Recovery Intent Journal**: Logs `pending` intents before filesystem moves and reconciles interrupted operations safely
- **Interactive Dry-Run Mode**: Preview every single planned move before committing changes
- **Duplicate Detection & Quarantine Trash**: MD5/SHA hash + dHash near-duplicate scanning with storage analytics and restorable Quarantine Trash
- **Path Validation**: Blocks path traversal (`..`), symlinks, null bytes, and protected system directories
- **Single-Instance Guard**: Prevents concurrent GUI instances from contending on the database

### 🤖 Automation Features
**Because Who Wants to Organize Manually?:**
- **Multi-Folder Watcher**: Real-time monitoring across one or more watch profiles via **watchdog**
- **Scheduler**: Persistent cron/interval schedules powered by **APScheduler**
- **CLI Mode**: Headless automation (`--dry-run`, `--yes`, `--organize`, `--recursive`, `--command`, `--undo-last`, `--redo`)
- **Natural Language Parser**: Regex + optional **spaCy** parser for human-friendly commands
- **Auto-conflict Resolution**: Non-overwriting destination allocation without accidental data loss

### 💎 Quality-of-Life Stuff
**The Little Things That Matter:**
- **PyQt6 GUI** with drag-and-drop support, searchable history, session inspection, and Duplicates & Storage tab
- Rotating log files and detailed operation logs
- Search and category filtering over selected files
- JSON-based settings and portable models (`config.json`, `categories.json`, `ai_model.json`)
- Headless CLI fallback for automation workflows

---

## 🚀 Let's Get Started

### What You'll Need
- **Python 3.8+** (grab it from [python.org](https://www.python.org/downloads/))
- **4GB RAM minimum** (8GB if you want Sentence Transformers to run smoothly)
- **~500MB free space** (mostly for optional local AI models)
- **Windows/macOS/Linux**

### Option 1: I Just Want It to Work (Windows Installer)
1. Head to [Releases](https://github.com/rolan-r-n-r/Sortify/releases)
2. Download the `.exe` installer
3. Run it (Windows Defender may warn on unsigned installers)
4. Click "More Info" → "Run Anyway"
5. Done! Launch from Start Menu

### Option 2: I'm a Developer (From Source)
```bash
# Clone the repo
git clone https://github.com/rolan-r-n-r/Sortify.git
cd Sortify

# Create virtual environment
python -m venv venv

# Activate it
# On Windows:
venv\Scripts\activate
# On macOS/Linux:
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Optional: install spaCy English model for NLP command parsing
python -m spacy download en_core_web_sm

# Launch!
python main.py
```

---

## 💡 How to Actually Use This Thing

### 🖥️ GUI Mode (The Easy Way)
1. **Launch the app** (`python main.py` or use the installer)
2. **Drag & drop** files/folders into the window, or click **"Select Files"** / **"Select Folder"**
3. Toggle **"Preview Changes Before Moving"** to inspect or override categories interactively
4. Hit **"Organize"** (or **"Move Files"**) to sort files
5. Use the **History** tab (or toolbar) to **Undo** / **Redo** / **Undo Session**, or open **Duplicates & Storage** to quarantine redundant duplicates

#### Auto-Watch Mode (Set It & Forget It):
1. Click **"Auto-Sort"** in the toolbar, or configure single/multi-folder watch profiles and destination templates in **Settings**
2. Pick one or more folders to monitor (e.g., `C:\Users\You\Downloads`)
3. Sortify will organize new files in real-time in the background

### ⌨️ CLI Mode (For Power Users & Automation)

#### Preview Mode (Safe):
```bash
python main.py --dry-run --source "C:\Users\You\Downloads" --organize
```
This shows a table of **what would happen** without moving anything.

#### Auto Mode (`--yes`):
```bash
python main.py --yes --source "C:\Users\You\Downloads" --organize --recursive
```
Auto-confirms file moves recursively.

#### Custom Destination:
```bash
python main.py --yes --source "~/Downloads" --dest "~/Documents" --folder "My Sorted Files"
```

#### Natural Language Command:
```bash
python main.py --command "Move all PDFs older than 30 days to Archive" --source "~/Downloads" --dry-run
```

#### Undo / Redo & Verbose Logging:
```bash
python main.py --undo-last
python main.py --redo
python main.py --debug
```

---

## 🎯 Real-World Use Cases

### For Students:
- Auto-sort lecture slides, assignments, and research papers
- Separate textbook PDFs from notes
- Organize screenshots from online classes

### For Photographers:
- Detect and categorize RAW vs. JPEG
- Separate photos by metadata and find near-duplicate images
- Identify AI-generated images mixed in your portfolio

### For Remote Workers:
- Sort invoices, contracts, resumes, and receipts automatically
- Archive old project files via natural language or rules
- Organize meeting screenshots and recordings

### For Digital Hoarders:
- Clean up Downloads across multiple watch profiles
- Find duplicates with storage analytics and move copies to Quarantine Trash
- Recover anytime using full undo/redo and session rollback

---

## 🐛 When Things Go Wrong

### "The AI model is downloading forever!"
- First Sentence Transformer run caches model weights in `~/.cache/huggingface`
- Once cached locally, startup uses local models immediately without blocking

### "I can't move files / Permission denied"
- On Windows: Run as Administrator only if sorting protected locations (user directories rarely need it)
- On Linux/Mac: Check folder permissions with `ls -la`
- Sortify writes rotating `debug.log` files (5 MB × 3 backups, INFO level by default or `--debug`) to your OS app-data directory:
  - Windows: `%APPDATA%\Sortify\debug.log`
  - macOS: `~/Library/Application Support/Sortify/debug.log`
  - Linux: `~/.local/share/sortify/debug.log`

### "Database is locked" Error
- Only one GUI instance of Sortify can run at a time (by design, to prevent database contention)
- Close any other Sortify windows and try again

### "Some PDFs/Word docs aren't being read"
- Make sure you have the required Python packages installed:
  - **pypdf** / **PyPDF2** for PDF extraction
  - **python-docx** for Word docs
- Check your `debug.log` for specific extraction warnings (encrypted/password-protected PDFs are safely skipped)

### "Windows Defender keeps blocking it!"
- Unsigned `.exe` builds can trigger Defender warnings
- Add an exclusion or build/run directly from source (Option 2 above)

### "It moved something I didn't want moved!"
- Click the **History** tab in the GUI (or run `python main.py --undo-last`)
- Database and safety quarantine directories live in `data/` when running from source, or inside the OS app-data folder when packaged

### "I found a bug!"
- [Open an issue](https://github.com/rolan-r-n-r/Sortify/issues)
- Include:
  - What you did
  - What you expected
  - What actually happened
  - Your `debug.log` file (sanitize sensitive paths)

---

## 🤝 Want to Contribute?

We'd love your help. Here's how:

- 🐛 **Report Bugs**: [Open an issue](https://github.com/rolan-r-n-r/Sortify/issues)
- 💡 **Suggest Features**: Same place, just tell us your idea
- 🔧 **Submit PRs**: Fork, code, test, submit. Check [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines
- ⭐ **Star the Repo**: Seriously, it makes our day

---

## 📖 How It Works

**Tech Stack:**
- **GUI**: PyQt6 (native, cross-platform)
- **AI / ML**: scikit-learn TF-IDF / Naive Bayes (`ai_model.json`) + optional Sentence Transformers (`all-MiniLM-L6-v2`)
- **NLP**: Regex + optional spaCy (`en_core_web_sm`) command parsing
- **Image Analysis**: Pillow (EXIF, metadata, dimensions, dHash similarity) + optional local OCR (`pytesseract`)
- **File Watching**: watchdog (`FolderWatcher` and `MultiFolderWatcher`)
- **Database**: SQLite WAL mode with integrity checks and intent recovery
- **Concurrency**: APScheduler + Qt worker threads

**Architecture Highlights:**
- Modular design: `core/` for headless business logic (no PyQt6 imports), `ui/` for the PyQt6 interface
- Safety-first: Path traversal blocking, symlink guards, atomic collision handling, and Quarantine Trash
- Extensible: Add custom categories, priority rules, watch profiles, and destination templates
- Well-tested: Run `python -m pytest tests/` for the automated test suite

---

## 📄 License

**MIT License** — see [LICENSE](LICENSE) for details.

---

<div align="center">

### 👨‍💻 Made With Love By

**Rolan Lobo**  
📧 [rolanlobo901@gmail.com](mailto:rolanlobo901@gmail.com)  
🔗 [GitHub](https://github.com/rolan-r-n-r)

---

*Built with ❤️, ☕, local AI, and an obsession with organized folders.*

**If this saved you even 5 minutes of your life, smash that ⭐ button!**

</div>
