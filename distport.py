#!/usr/bin/env python3

import argparse
import subprocess
import sys
import tempfile
import shutil
import pathlib
import tarfile
import stat
import re
from elftools.elf.elffile import ELFFile
import requests

# Repology repo name mapping (distro CLI name → Repology repo identifiers)
REPOLOGY_REPOS = {
    "arch": ["arch"],
    "fedora": ["fedora_40", "fedora_39", "fedora_rawhide"],
    "ubuntu": ["ubuntu_24_04", "ubuntu_22_04"],
    "opensuse": ["opensuse_tumbleweed", "opensuse_leap_15_6"],
}

def parse_version_string(v_str: str) -> tuple[int, ...]:
    """
    Parses a version string into a tuple of integers for comparison.
    Handles '1.2.3', '1.2.3-1', etc.
    """
    if not v_str:
        return (0,)
    # Remove epoch if present
    if ":" in v_str:
        v_str = v_str.split(":", 1)[1]
    # Extract leading version numbers
    match = re.match(r"^(\d+(?:\.\d+)*)", v_str)
    if match:
        return tuple(int(p) for p in match.group(1).split("."))
    return (0,)

def get_repology_project_info(project: str, target: str) -> dict | None:
    """
    Queries Repology for a canonical project and returns target distro info.
    """
    url = f"https://repology.org/api/v1/project/{project}"
    headers = {"User-Agent": "distport/0.1 (CLI portability tool)"}
    
    try:
        r = requests.get(url, headers=headers, timeout=10)
    except requests.RequestException:
        return None
    
    if r.status_code != 200:
        return None
        
    packages = r.json()
    if not packages:
        return None
        
    target_repos = REPOLOGY_REPOS.get(target, [target])
    target_entry = None
    
    for pkg in packages:
        if pkg.get("repo") in target_repos:
            # Prefer newest/active
            if target_entry is None or pkg.get("status") == "newest":
                target_entry = pkg
                
    if not target_entry:
        return None
        
    return {
        "package": target_entry.get("name") or target_entry.get("binname"),
        "version": target_entry.get("version"),
        "status": target_entry.get("status"),
    }


# SONAME → Canonical upstream project mapping
# Pattern-based to handle versioned SONAMEs (e.g., libssl.so.3, libncursesw.so.6)
# Each tuple: (regex_pattern, canonical_project_name)
SONAME_PATTERNS = [
    (r"^libc\.so\.\d+$", "glibc"),
    (r"^libm\.so\.\d+$", "glibc"),           # math library (part of glibc)
    (r"^libpthread\.so\.\d+$", "glibc"),     # POSIX threads (part of glibc)
    (r"^libdl\.so\.\d+$", "glibc"),          # dynamic loader (part of glibc)
    (r"^librt\.so\.\d+$", "glibc"),          # realtime extensions (part of glibc)
    (r"^libncurses\w*\.so\.\d+$", "ncurses"),
    (r"^libssl\.so\.\d+$", "openssl"),
    (r"^libcrypto\.so\.\d+$", "openssl"),
    (r"^libz\.so\.\d+$", "zlib"),
    (r"^libpcre2-\d+\.so\.\d+$", "pcre2"),
    (r"^libpcre\.so\.\d+$", "pcre"),
    (r"^libreadline\.so\.\d+$", "readline"),
    (r"^libhistory\.so\.\d+$", "readline"),  # history library (part of readline)
    (r"^libstdc\+\+\.so\.\d+$", "gcc"),      # C++ standard library
    (r"^libgcc_s\.so\.\d+$", "gcc"),         # GCC runtime
]

def resolve_soname_to_project(soname: str) -> str | None:
    """
    Resolves a SONAME (e.g., libncursesw.so.6) to its canonical upstream project name.
    
    Returns:
        Canonical project name (e.g., "ncurses") or None if unresolved.
    
    This function is pure: no side effects, no network calls, no guessing.
    If a SONAME cannot be matched, returns None explicitly.
    """
    for pattern, project in SONAME_PATTERNS:
        if re.match(pattern, soname):
            return project
    return None


def resolve_all_sonames(needed: set[str]) -> tuple[bool, dict[str, str], list[str]]:
    """
    Resolves all DT_NEEDED SONAMEs to canonical project names.
    
    Args:
        needed: Set of SONAME strings from ELF analysis
        
    Returns:
        (success, resolved_map, unresolved_list)
        - success: True if all SONAMEs resolved
        - resolved_map: {soname: project_name} for resolved entries
        - unresolved_list: List of SONAMEs that could not be resolved
    """
    resolved = {}
    unresolved = []
    
    for soname in sorted(needed):
        project = resolve_soname_to_project(soname)
        if project:
            resolved[soname] = project
        else:
            unresolved.append(soname)
    
    return len(unresolved) == 0, resolved, unresolved


def run_cmd(cmd: list[str], check=True) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=check
    )

def extract_package(pkg_path: pathlib.Path, work_dir: pathlib.Path, pkg_format: str):
    """Extract package payload using bsdtar (universal for deb/rpm)."""
    print(f"Extracting {pkg_format.upper()} with bsdtar...")
    
    try:
        if pkg_format == "deb":
            # .deb files contain nested archives: data.tar.* has the actual files
            # First extract the outer archive
            run_cmd(["bsdtar", "-C", str(work_dir), "-xf", str(pkg_path)])
            
            # Find and extract data.tar.*
            data_tar = None
            for pattern in ["data.tar.zst", "data.tar.xz", "data.tar.gz", "data.tar.bz2", "data.tar"]:
                candidate = work_dir / pattern
                if candidate.exists():
                    data_tar = candidate
                    break
            
            if not data_tar:
                print("❌ Invalid .deb — missing data.tar.*")
                sys.exit(1)
            
            # Extract data.tar.* in place
            run_cmd(["bsdtar", "-C", str(work_dir), "-xf", str(data_tar)])
            
            # Clean up intermediate files
            for f in ["debian-binary", "data.tar.zst", "data.tar.xz", "data.tar.gz", 
                      "data.tar.bz2", "data.tar", "control.tar.xz", "control.tar.gz", "control.tar.zst"]:
                (work_dir / f).unlink(missing_ok=True)
        else:
            # RPM extracts flat with bsdtar
            run_cmd(["bsdtar", "-C", str(work_dir), "-xf", str(pkg_path)])
            
    except subprocess.CalledProcessError as e:
        print(f"❌ Extraction failed: {e.stderr.strip()}")
        sys.exit(1)


def get_package_control(pkg_path: pathlib.Path, work_dir: pathlib.Path, pkg_format: str) -> dict:
    """Parse package metadata into a unified control dict."""
    control = {
        "package": "unknown",
        "version": "",
        "description": "",
        "depends_count": 0,
        "has_scripts": False,
    }
    
    if pkg_format == "deb":
        # Extract DEBIAN control files
        control_dir = work_dir / "DEBIAN"
        control_dir.mkdir(exist_ok=True)
        try:
            run_cmd(["dpkg-deb", "--control", str(pkg_path), str(control_dir)])
        except subprocess.CalledProcessError:
            print("❌ Failed to extract .deb control files")
            sys.exit(1)
        
        control_file = control_dir / "control"
        if control_file.exists():
            for line in control_file.read_text().splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    key = key.strip().lower()
                    value = value.strip()
                    if key == "package":
                        control["package"] = value
                    elif key == "version":
                        control["version"] = value
                    elif key == "description":
                        control["description"] = value
                    elif key == "depends":
                        deps = [d.strip() for d in value.replace("\n", " ").split(",") if d.strip()]
                        control["depends_count"] = len(deps)
        
        # Check for scripts
        scripts = ["preinst", "postinst", "prerm", "postrm"]
        for script in scripts:
            script_path = control_dir / script
            if script_path.exists() and script_path.stat().st_size > 100:
                control["has_scripts"] = True
                break
                
    elif pkg_format == "rpm":
        # Try rpm command first, fall back to filename parsing
        rpm_available = shutil.which("rpm") is not None
        
        if rpm_available:
            # Get name and version
            try:
                result = run_cmd(["rpm", "-qp", "--qf", "%{NAME} %{VERSION}-%{RELEASE}\n", str(pkg_path)], check=False)
                if result.returncode == 0:
                    parts = result.stdout.strip().split(" ", 1)
                    control["package"] = parts[0] if parts else "unknown"
                    control["version"] = parts[1] if len(parts) > 1 else ""
            except:
                pass
            
            # Get description
            try:
                result = run_cmd(["rpm", "-qpi", str(pkg_path)], check=False)
                if result.returncode == 0:
                    in_desc = False
                    desc_lines = []
                    for line in result.stdout.splitlines():
                        if line.startswith("Description :"):
                            in_desc = True
                            desc_lines.append(line.split(":", 1)[1].strip())
                        elif in_desc:
                            if line.startswith(" ") or not line.strip():
                                desc_lines.append(line.strip())
                            else:
                                break
                    control["description"] = " ".join(desc_lines).strip()
            except:
                pass
            
            # Get requires count
            try:
                result = run_cmd(["rpm", "-qp", "--requires", str(pkg_path)], check=False)
                if result.returncode == 0:
                    # Filter out rpmlib() and config() pseudo-deps
                    real_deps = [l for l in result.stdout.strip().splitlines() 
                                if l and not l.startswith("rpmlib(") and not l.startswith("config(")]
                    control["depends_count"] = len(real_deps)
            except:
                pass
            
            # Check for scripts
            try:
                result = run_cmd(["rpm", "-qp", "--scripts", str(pkg_path)], check=False)
                if result.returncode == 0:
                    # Non-empty scripts output means has scripts
                    if result.stdout.strip() and len(result.stdout.strip()) > 100:
                        control["has_scripts"] = True
            except:
                pass
        
        # Fallback: parse from filename if rpm command unavailable or failed
        if control["package"] == "unknown":
            # Parse: name-version-release.arch.rpm
            fname = pkg_path.stem  # Remove .rpm
            # Remove arch suffix
            for arch in [".x86_64", ".aarch64", ".noarch", ".i686"]:
                if fname.endswith(arch):
                    fname = fname[:-len(arch)]
                    break
            # Split name-version-release
            parts = fname.rsplit("-", 2)
            if len(parts) >= 2:
                control["package"] = parts[0]
                control["version"] = "-".join(parts[1:])
            else:
                control["package"] = fname
    
    return control


def early_refusal_checks(control: dict, work_dir: pathlib.Path, pkg_format: str):
    """Check for red flags that prevent safe porting."""
    
    # Script check (unified)
    if control.get("has_scripts"):
        return False, f"Non-trivial {pkg_format.upper()} scripts detected"
    
    # Dependency count
    if control.get("depends_count", 0) > 10:
        return False, f"Too many dependencies ({control['depends_count']} > 10)"
    
    # systemd units
    unit_paths = list((work_dir / "lib" / "systemd").rglob("*.service")) + \
                 list((work_dir / "lib" / "systemd").rglob("*.timer")) + \
                 list((work_dir / "lib" / "systemd").rglob("*.socket")) + \
                 list((work_dir / "etc" / "systemd").rglob("*")) + \
                 list((work_dir / "usr" / "lib" / "systemd").rglob("*.service"))
    if unit_paths:
        return False, f"systemd units detected ({unit_paths[0].name})"
    
    # Kernel modules
    if list(work_dir.rglob("*.ko")):
        return False, "Kernel modules detected"
    
    # PAM/D-Bus
    if list(work_dir.rglob("*.pam")) or list(work_dir.rglob("dbus-1")):
        return False, "PAM or D-Bus system config detected"
    
    return True, ""

def find_elf_files(work_dir: pathlib.Path) -> list[pathlib.Path]:
    elf_files = []
    for file_path in work_dir.rglob("*"):
        if file_path.is_file() and not file_path.is_symlink() and "DEBIAN" not in file_path.parts:
            try:
                with open(file_path, 'rb') as f:
                    if f.read(4) == b'\x7fELF':
                        elf_files.append(file_path)
            except:
                pass
    print(f"Found {len(elf_files)} ELF file(s)")
    return elf_files

def get_glibc_requirements(elf_path: pathlib.Path) -> set[str]:
    requirements = set()
    try:
        with open(elf_path, 'rb') as f:
            elffile = ELFFile(f)
            for section in elffile.iter_sections():
                if section.name == '.gnu.version_r':
                    for entry in section.iter_versions():
                        for aux in entry:
                            if hasattr(aux, 'name') and aux.name.startswith('GLIBC_'):
                                name = aux.name.decode() if isinstance(aux.name, bytes) else aux.name
                                requirements.add(name)
    except:
        pass
    return requirements

def parse_glibc_ver(ver_str: str) -> tuple[int, ...]:
    if not ver_str.startswith("GLIBC_"):
        return (0,)
    parts = ver_str[7:].split(".")
    return tuple(int(p) for p in parts + ['0'] * (3 - len(parts)))

def get_host_glibc_version() -> str:
    try:
        output = subprocess.check_output(["/lib64/ld-linux-x86-64.so.2", "--version"],
                                         stderr=subprocess.STDOUT, text=True)
        match = re.search(r'GNU libc\) (\d+\.\d+)', output)
        if match:
            return match.group(1)
    except:
        pass
    try:
        output = subprocess.check_output(["ldd", "--version"],
                                         stderr=subprocess.STDOUT, text=True)
        match = re.search(r'(\d+\.\d+)', output.splitlines()[0])
        if match:
            return match.group(1)
    except:
        pass
    return "unknown"

def analyze_elf_files(elf_files: list[pathlib.Path], work_dir: pathlib.Path) -> tuple[bool, str, dict]:
    analysis = {
        "needed": set(),
        "interpreters": set(),
        "rpaths": set(),
        "glibc_reqs": set()
    }

    for elf_path in elf_files:
        rel_path = elf_path.relative_to(work_dir)
        print(f"\nAnalyzing: {rel_path}")
        try:
            with open(elf_path, 'rb') as f:
                elffile = ELFFile(f)

                interp_sec = elffile.get_section_by_name('.interp')
                if interp_sec:
                    interp = interp_sec.data().rstrip(b'\0').decode()
                    analysis["interpreters"].add(interp)

                dyn_sec = elffile.get_section_by_name('.dynamic')
                if dyn_sec:
                    for tag in dyn_sec.iter_tags():
                        if tag.entry.d_tag == 'DT_NEEDED':
                            analysis["needed"].add(tag.needed)
                        elif tag.entry.d_tag in ('DT_RPATH', 'DT_RUNPATH'):
                            analysis["rpaths"].add(tag.rpath)

                analysis["glibc_reqs"].update(get_glibc_requirements(elf_path))

        except Exception as e:
            print(f"   Parse failed: {e}")

    print("\nELF Summary:")
    print(f"  SONAME deps: {', '.join(sorted(analysis['needed'])) or 'none'}")
    print(f"  Interpreter: {', '.join(sorted(analysis['interpreters'])) or 'none'}")
    print(f"  RPATH/RUNPATH: {', '.join(sorted(analysis['rpaths'])) or 'none'}")
    print(f"  GLIBC reqs: {', '.join(sorted(analysis['glibc_reqs'])) or 'none'}")

    if len(analysis["needed"]) > 10:
        return False, f"Too many SONAME deps ({len(analysis['needed'])} > 10)", analysis

    if analysis["glibc_reqs"]:
        max_req = max(parse_glibc_ver(v) for v in analysis["glibc_reqs"])
        print(f"Max GLIBC required: {max_req}")
    else:
        max_req = (0, 0, 0)

    host_ver = get_host_glibc_version()
    host_tuple = tuple(map(int, host_ver.split('.')[:3])) if host_ver != "unknown" else (999, 999, 999)
    print(f"Host GLIBC: {host_ver} → {host_tuple}")

    if max_req > host_tuple:
        return False, f"Requires newer GLIBC {max_req} (> host {host_tuple})", analysis

    return True, "", analysis

    return all_ok, refusal_reason, {}

def decide_dependency_actions(resolved_map: dict[str, str], target: str, work_dir: pathlib.Path) -> tuple[bool, str, dict[str, str]]:
    print(f"\nDependency Actions ({target}):")
    all_ok = True
    refusal_reason = ""
    actions = {}

    for soname in sorted(resolved_map.keys()):
        project = resolved_map[soname]
        
        # 1. Parse Required Version from SONAME (e.g. libncursesw.so.6 -> 6)
        try:
            parts = soname.split(".so.")
            req_ver_str = parts[1] if len(parts) == 2 else "0"
        except:
            req_ver_str = "0"
        
        # 2. Get Target Info
        repo_info = get_repology_project_info(project, target)
        target_ver_str = repo_info["version"] if repo_info else None
        
        action = None
        reason = ""
        is_allowed = False
        
        # 3. Decision Logic
        if target_ver_str:
            # Rule: Always allow glibc if present
            if project == "glibc":
                is_allowed = True
                reason = f"target provides {project} {target_ver_str}"
            else:
                # Rule: Equal or newer version -> allow
                tv = parse_version_string(target_ver_str)
                rv = parse_version_string(req_ver_str)
                if tv >= rv:
                    is_allowed = True
                    reason = f"target provides {project} {target_ver_str}"
                else:
                    reason = f"target older ({target_ver_str} < {req_ver_str})"
        else:
            reason = "target missing"
            
        if is_allowed:
            action = "allow"
        else:
            # Check payload for bundling
            has_payload = False
            try:
                # Check directly in recursion for file
                next(work_dir.rglob(soname))
                has_payload = True
            except StopIteration:
                pass
            
            if has_payload:
                # Rule: Refuse bundling for glibc/ld-linux
                if project == "glibc":
                    action = "refuse"
                    reason += ", glibc/ld-linux cannot be bundled"
                else:
                    action = "bundle"
                    reason += ", payload contains .so"
            else:
                action = "refuse"
                reason += ", not in payload"
                
        # Output
        print(f"{soname} → {action} ({reason})")
        actions[soname] = action
        
        if action == "refuse":
            all_ok = False
            refusal_reason = f"Refused dependency: {soname} ({project})"

    return all_ok, refusal_reason, actions

def bundle_openssl_dependencies(actions: dict, work_dir: pathlib.Path, appdir: pathlib.Path):
    if "openssl" not in actions or actions["openssl"] != "bundle":
        return True, ""

    print("Bundling OpenSSL libraries (libssl + libcrypto) for compatibility")

    openssl_libs = ["libssl.so", "libcrypto.so"]
    bundled = []
    for prefix in openssl_libs:
        candidates = list(work_dir.rglob(f"{prefix}.*"))
        if not candidates:
            return False, f"OpenSSL bundle required but {prefix}.* not found in payload (multi-package dependency)"
        # Take first (versioned) match
        src = candidates[0]
        dst = appdir / "lib" / src.name
        shutil.copy2(src, dst)
        bundled.append(src.name)
        print(f"  Bundled {src.name}")
        # Patch bundled lib rpath to $ORIGIN (self-contained)
        try:
            run_cmd(["patchelf", "--force-rpath", "--set-rpath", "$ORIGIN", str(dst)])
        except:
            return False, f"patchelf failed on bundled {src.name}"

    print(f"Bundled OpenSSL libs: {bundled}")
    return True, ""

def patch_binaries(elf_files: list[pathlib.Path], appdir: pathlib.Path, work_dir: pathlib.Path):
    lib_dir = appdir / "lib"
    lib_dir.mkdir(exist_ok=True)

    for elf_path in elf_files:
        rel_path = elf_path.relative_to(work_dir)
        target_path = appdir / rel_path.parent
        target_path.mkdir(parents=True, exist_ok=True)
        shutil.copy2(elf_path, target_path / elf_path.name)

        patched_path = target_path / elf_path.name
        patched_path.chmod(patched_path.stat().st_mode | stat.S_IEXEC)

        print(f"Patching {rel_path} with relative RPATH")
        try:
            run_cmd(["patchelf", "--force-rpath", "--set-rpath", "$ORIGIN/../lib", str(patched_path)])
        except subprocess.CalledProcessError as e:
            return False, f"patchelf failed: {e.stderr.strip()}"

    return True, ""

def build_appimage(appdir: pathlib.Path, output_path: pathlib.Path, package_name: str):
    # AppRun
    apprun = appdir / "AppRun"
    apprun.write_text(f"""#!/bin/bash
HERE="$(dirname "$(readlink -f "${{0}}")")"
exec "${{HERE}}/usr/bin/{package_name}" "$@"
""")
    apprun.chmod(0o755)

    # Minimal CLI .desktop at AppDir ROOT (required by appimagetool)
    desktop = appdir / f"{package_name}.desktop"
    desktop.write_text(f"""[Desktop Entry]
Type=Application
Name={package_name.capitalize()}
Exec={package_name}
Icon={package_name}
Terminal=true
Categories=Utility;ConsoleOnly;
NoDisplay=true
""")

    # Minimal 1x1 transparent PNG icon at AppDir ROOT (required by appimagetool)
    # This is a valid 1x1 transparent PNG (67 bytes)
    icon_png = bytes([
        0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A,  # PNG signature
        0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,  # IHDR chunk
        0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,  # 1x1
        0x08, 0x06, 0x00, 0x00, 0x00, 0x1F, 0x15, 0xC4,  # 8-bit RGBA
        0x89, 0x00, 0x00, 0x00, 0x0A, 0x49, 0x44, 0x41,  # IDAT chunk
        0x54, 0x78, 0x9C, 0x63, 0x00, 0x01, 0x00, 0x00,  # compressed
        0x05, 0x00, 0x01, 0x0D, 0x0A, 0x2D, 0xB4, 0x00,  # data
        0x00, 0x00, 0x00, 0x49, 0x45, 0x4E, 0x44, 0xAE,  # IEND chunk
        0x42, 0x60, 0x82
    ])
    icon = appdir / f"{package_name}.png"
    icon.write_bytes(icon_png)

    print(f"Building AppImage → {output_path}")
    try:
        run_cmd(["appimagetool", str(appdir), str(output_path)])
        print(f"✅ Portable AppImage created: {output_path}")
        return True, ""
    except subprocess.CalledProcessError as e:
        return False, f"appimagetool failed: {e.stderr.strip()}"
        
def main():
    parser = argparse.ArgumentParser(
        description="distport: Binary Portability Mapper (.deb/.rpm → AppImage for simple CLI tools)"
    )
    parser.add_argument("pkg_file", help="Path to input .deb or .rpm package")
    parser.add_argument("--output", "-o", help="Output AppImage path")
    parser.add_argument(
        "--target",
        choices=["arch", "fedora", "ubuntu", "opensuse"],
        default="arch",
        help="Target distro for dependency mapping (default: arch)",
    )
    parser.add_argument(
        "--format",
        choices=["deb", "rpm", "auto"],
        default="auto",
        help="Package format (auto detects by extension)",
    )

    args = parser.parse_args()

    pkg_path = pathlib.Path(args.pkg_file).resolve()
    if not pkg_path.is_file():
        print("❌ Error: Package file not found")
        sys.exit(1)

    # Detect format
    pkg_format = args.format
    if pkg_format == "auto":
        if pkg_path.suffix == ".rpm":
            pkg_format = "rpm"
        else:
            pkg_format = "deb"

    print("distport starting...")
    print(f"Input {pkg_format.upper()}: {pkg_path}")
    print(f"Target distro: {args.target}")

    work_dir = pathlib.Path(tempfile.mkdtemp(prefix="distport_"))
    print(f"Working in: {work_dir}")

    try:
        # Extract package
        extract_package(pkg_path, work_dir, pkg_format)
        
        # Get control metadata
        control = get_package_control(pkg_path, work_dir, pkg_format)
        print(f"Package: {control.get('package', 'unknown')} {control.get('version', '')}")
        desc = control.get('description', '')
        print(f"Description: {desc.splitlines()[0] if desc else 'No description'}")

        safe, reason = early_refusal_checks(control, work_dir, pkg_format)
        if not safe:
            print(f"❌ Refused: {reason}")
            print("   Cannot safely port — requires system integration.")
            print("   Fallback: Use upstream AppImage/Flatpak if available.")
            sys.exit(1)

        print("✅ Passed early safety checks — next: ELF analysis")

        elf_files = find_elf_files(work_dir)
        if not elf_files:
            print("❌ No ELF binaries found — nothing to port")
            sys.exit(1)

        safe, reason, analysis = analyze_elf_files(elf_files, work_dir)
        if not safe:
            print(f"❌ Refused: {reason}")
            print("   Cannot safely port.")
            print("   Fallback: Use upstream AppImage/Flatpak if available.")
            sys.exit(1)

        print("✅ ELF analysis passed — next: SONAME resolution")

        # Resolve SONAMEs to canonical project names
        all_resolved, resolved_map, unresolved = resolve_all_sonames(analysis["needed"])
        
        print("\nSONAME → Project Resolution:")
        for soname, project in resolved_map.items():
            print(f"  Resolved SONAME {soname} → project {project}")
        
        if not all_resolved:
            print(f"\n❌ Refused: Unrecognized SONAMEs: {', '.join(unresolved)}")
            print("   Cannot determine upstream project for these libraries.")
            print("   Add them to SONAME_PATTERNS or use upstream AppImage/Flatpak.")
            sys.exit(1)
        
        print("✅ All SONAMEs resolved — next: Repology dependency mapping")

        safe, reason, actions = decide_dependency_actions(resolved_map, args.target, work_dir)
        if not safe:
            print(f"❌ Refused: {reason}")
            print("   Fallback: Use upstream AppImage/Flatpak if available.")
            sys.exit(1)

        print("✅ Dependency mapping passed — next: Binary patching & AppImage build")

        appdir = work_dir / "AppDir"
        appdir.mkdir(exist_ok=True)
        
        # Bundle OpenSSL dependencies if needed
        safe, reason = bundle_openssl_dependencies(actions, work_dir, appdir)
        if not safe:
            print(f"❌ Bundling failed: {reason}")
            sys.exit(1)

        safe, reason = patch_binaries(elf_files, appdir, work_dir)
        if not safe:
            print(f"❌ Refused: {reason}")
            sys.exit(1)

        package_name = control.get("package", "app")
        output_path = pathlib.Path(args.output or f"{package_name}.AppImage").resolve()

        safe, reason = build_appimage(appdir, output_path, package_name)
        if not safe:
            print(f"❌ AppImage build failed: {reason}")
            sys.exit(1)

    except Exception as e:
        print(f"❌ Unexpected error: {e}")
        import traceback

        traceback.print_exc()
        sys.exit(1)
    finally:
        # Uncomment for production cleanup
        # shutil.rmtree(work_dir)
        pass

if __name__ == "__main__":
    main()