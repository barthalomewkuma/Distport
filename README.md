# Distport: The "No-Nonsense" Package → AppImage Converter

**Version:** 0.2 (CLI + GUI)  
**Target:** Stateless CLI Utilities  
**Input:** `.deb` (Debian/Ubuntu) | `.rpm` (Fedora/OpenSUSE)  
**Output:** `.AppImage` (Portable Linux Executable)

---

## 🚀 The Pitch
You have a simple CLI tool (like `tree`, `htop`, or `bat`). You want it to run **everywhere**—on Arch, Fedora, an ancient CentOS server, or a steam deck—without touching a package manager.

**Distport** takes a standard `.deb` or `.rpm` file and surgically repacks it into a single, portable AppImage. No root required. No dependencies installed on the host.

It's not a magic wand that ports Photoshop to Linux. It's a scalpel for CLI tools.

## 🛑 The Philosophy (Hard Rules)
We built Distport with a "Safety First" mindset. Real portability creates a messy dependency hell, so Distport is intentionally strict.

**We Refuse to Build If:**
*   **The package is messy:** If it has `preinst/postinst` (deb) or `%pre/%post` (rpm) scripts that modify the system (adding users, touching `/etc`), we reject it.
*   **It demands integration:** No `systemd` units, no PAM modules, no D-Bus configurations. We build *portable apps*, not system services.
*   **It's an octopus:** If it has >10 dependencies, it's too complex for this converter.
*   **It's bleeding edge:** If the binary requires a glibc version newer than the host system, we abort. (You can't easily bundle glibc safely).

**Result:** If Distport says "Yes", the output works. If it says "No", it saves you from a broken build.

## 🔧 How It Works (The Pipeline)

1.  **Extraction**: We extract the package using `bsdtar` (universal for both .deb and .rpm).
2.  **The Bouncer (Safety Checks)**: We scan the extracted files. Any sign of system integration (systemd, scripts, excessive deps) causes an immediate hard stop.
3.  **ELF Forensics**: We analyze the binary using `pyelftools`.
    *   What libraries does it need? (`DT_NEEDED`)
    *   What interpreter/loader does it expect?
    *   **Crucial:** We check symbol versions to ensure it doesn't require a glibc newer than what most distros provide.
4.  **Dependency Resolution**: We resolve each SONAME to its canonical project and use Repology API to check target distro compatibility.
    *   **Allow**: Target provides equal/newer version
    *   **Bundle**: Target missing/older AND library in payload (currently: OpenSSL only)
    *   **Refuse**: Missing from payload or unbundlable (glibc, ld-linux)
5.  **Binary Patching**: We use `patchelf` to rewrite the internal `RPATH` of binaries so they look for libraries *inside* the AppImage (`$ORIGIN/../lib`).
6.  **Packaging**: We generate a minimal startup script (`AppRun`) and a valid `.desktop` file (even for CLI tools), then feed it to `appimagetool` to bake the final single-file executable.

## 📦 Usage

### CLI (Primary Interface)

```bash
# Basic usage (auto-detect format)
python3 distport.py package.deb
python3 distport.py package.rpm

# Specify target distro (default: arch)
python3 distport.py tree.deb --target fedora

# Specify output path
python3 distport.py tree_2.2.1_amd64.deb -o tree.AppImage

# Force format detection
python3 distport.py package.rpm --format rpm
```

### GUI (Optional, Local-Only)

```bash
# Launch minimal Tkinter GUI
python3 gui_distport.py
```

**GUI Features:**
- File picker for .deb/.rpm
- Target distro dropdown
- Output path selector
- Live conversion log
- No web server, no network dependencies

## 🏗️ Current Status (v0.2)

**What Works:**
*   ✅ Simple C/C++ binaries (linked against `libc`).
*   ✅ `.deb` and `.rpm` input formats.
*   ✅ Automatic `RPATH` patching.
*   ✅ SONAME → Project resolution (glibc, ncurses, openssl, zlib, pcre, readline, gcc)
*   ✅ Repology API integration for dependency decisions.
*   ✅ OpenSSL bundling (libssl + libcrypto) when target distro is older.
*   ✅ AppImage metadata generation (icons, desktop entries).
*   ✅ Minimal Tkinter GUI wrapper.

**Limitations (Honest Engineering):**
*   **Glibc Cannot Be Bundled:** If the binary requires a newer glibc than the host, we refuse. (This is a fundamental Linux limitation).
*   **Limited Bundling:** Currently only OpenSSL libraries are bundled. Other libraries (ncurses, zlib) require target compatibility.
*   **Single Binary Focus:** We assume the package name matches the main binary name.

**Successfully Tested:**
- `tree` (Debian .deb) → ✅ Portable AppImage
- `curl` (Debian .deb) → ✅ With bundled OpenSSL
- `tree` (Fedora .rpm) → ✅ Pipeline works (some Rawhide binaries may have ABI issues)

## 🔮 Roadmap

*   **Expand Bundling:** Support ncurses, zlib, pcre when target is missing/older.
*   **Multi-binary Packages:** Better heuristics for packages with multiple binaries.
*   **Smarter Detection:** Auto-detect main executable from package metadata.

---
*Built with logic, Python, and a refusal to break user systems.*
