# Distport GUI Usage Guide

## Overview
The Distport GUI provides a simple, local-only graphical interface for converting `.deb` and `.rpm` packages to portable AppImages.

## Requirements
- Python 3.7+
- Tkinter (usually pre-installed with Python)
- All distport.py dependencies (bsdtar, patchelf, appimagetool, pyelftools)

## Launching the GUI

```bash
cd /home/harish/projects/Distport
python3 gui_distport.py
```

## Using the GUI

### Step 1: Select Package File
1. Click **"Browse..."** next to "Package File (.deb/.rpm)"
2. Select your `.deb` or `.rpm` file
3. The output path will be auto-populated with a suggested name

### Step 2: Choose Target Distribution
Select from the dropdown:
- **arch** (default) - Arch Linux
- **fedora** - Fedora
- **ubuntu** - Ubuntu
- **opensuse** - OpenSUSE

This determines dependency compatibility checking via Repology API.

### Step 3: Set Output Path (Optional)
- The GUI auto-suggests an output path based on the package name
- Click **"Browse..."** to change the location or filename

### Step 4: Convert
1. Click **"Convert to AppImage"**
2. Watch the live conversion log in the text area
3. Wait for completion (button will show "Converting..." while running)

### Step 5: Success!
- A dialog will ask if you want to make the AppImage executable
- Click "Yes" to automatically `chmod +x` the output file

## Features

### Live Output
The conversion log shows real-time output from distport.py:
- Package extraction status
- ELF analysis results
- Dependency resolution decisions
- Build progress
- Success/failure messages

### Error Handling
If conversion fails:
- Check the log for detailed error messages
- Common issues:
  - Package has system integration (systemd, scripts)
  - Too many dependencies (>10)
  - Newer glibc requirement than host
  - Missing libraries not in payload

### Clear Log
Click **"Clear Log"** button to reset the output area before a new conversion.

## Example Workflow

```
1. Launch GUI: python3 gui_distport.py
2. Browse to: tree.deb
3. Target: arch
4. Output: (auto-filled) tree.AppImage
5. Click "Convert to AppImage"
6. Wait for ✅ success message
7. Click "Yes" to make executable
8. Run: ./tree.AppImage --version
```

## Advantages Over CLI

- **Visual file selection** - No need to remember paths
- **Live feedback** - See conversion progress in real-time
- **Error dialogs** - Clear notifications on failure
- **Auto-suggestions** - Smart output path generation

## Architecture

The GUI is a thin wrapper around distport.py:
- Runs conversion in background thread (non-blocking UI)
- Calls `python3 distport.py` as subprocess
- Streams stdout to the log widget
- No duplicate logic - all conversion logic stays in distport.py

## Limitations

- **Local-only** - No web interface, no remote access
- **No batch processing** - One package at a time
- **No advanced options** - Uses default distport settings

For advanced usage, use the CLI:
```bash
python3 distport.py package.deb --target fedora --format auto
```

## Safety

The GUI maintains all safety guarantees of the CLI:
- Same refusal rules (scripts, systemd, excessive deps)
- Same ELF analysis
- Same dependency resolution logic
- No elevated privileges required

---

*Simple. Local. Safe.*
