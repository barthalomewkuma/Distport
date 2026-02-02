#!/usr/bin/env python3

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
import threading
import subprocess
import sys
import pathlib
import os

class DistportGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Distport - Package to AppImage Converter")
        self.root.geometry("800x600")
        self.root.resizable(True, True)
        
        # Variables
        self.pkg_path = tk.StringVar()
        self.output_path = tk.StringVar()
        self.target = tk.StringVar(value="arch")
        self.running = False
        
        # Build UI
        self.create_widgets()
        
    def create_widgets(self):
        # Main container
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        
        # Configure grid weights
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        main_frame.columnconfigure(1, weight=1)
        main_frame.rowconfigure(4, weight=1)
        
        # Package file selection
        ttk.Label(main_frame, text="Package File (.deb/.rpm):").grid(
            row=0, column=0, sticky=tk.W, pady=5
        )
        ttk.Entry(main_frame, textvariable=self.pkg_path, width=50).grid(
            row=0, column=1, sticky=(tk.W, tk.E), pady=5, padx=5
        )
        ttk.Button(main_frame, text="Browse...", command=self.browse_package).grid(
            row=0, column=2, pady=5
        )
        
        # Target distro selection
        ttk.Label(main_frame, text="Target Distribution:").grid(
            row=1, column=0, sticky=tk.W, pady=5
        )
        target_combo = ttk.Combobox(
            main_frame, 
            textvariable=self.target,
            values=["arch", "fedora", "ubuntu", "opensuse"],
            state="readonly",
            width=20
        )
        target_combo.grid(row=1, column=1, sticky=tk.W, pady=5, padx=5)
        
        # Output path
        ttk.Label(main_frame, text="Output AppImage:").grid(
            row=2, column=0, sticky=tk.W, pady=5
        )
        ttk.Entry(main_frame, textvariable=self.output_path, width=50).grid(
            row=2, column=1, sticky=(tk.W, tk.E), pady=5, padx=5
        )
        ttk.Button(main_frame, text="Browse...", command=self.browse_output).grid(
            row=2, column=2, pady=5
        )
        
        # Run button
        self.run_button = ttk.Button(
            main_frame, 
            text="Convert to AppImage", 
            command=self.run_conversion
        )
        self.run_button.grid(row=3, column=0, columnspan=3, pady=15)
        
        # Output log
        log_frame = ttk.LabelFrame(main_frame, text="Conversion Log", padding="5")
        log_frame.grid(row=4, column=0, columnspan=3, sticky=(tk.W, tk.E, tk.N, tk.S), pady=5)
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        
        self.log_text = scrolledtext.ScrolledText(
            log_frame, 
            wrap=tk.WORD, 
            width=80, 
            height=20,
            font=("Courier", 9)
        )
        self.log_text.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        
        # Clear log button
        ttk.Button(log_frame, text="Clear Log", command=self.clear_log).grid(
            row=1, column=0, pady=5
        )
        
    def browse_package(self):
        filename = filedialog.askopenfilename(
            title="Select Package File",
            filetypes=[
                ("Package files", "*.deb *.rpm"),
                ("Debian packages", "*.deb"),
                ("RPM packages", "*.rpm"),
                ("All files", "*.*")
            ]
        )
        if filename:
            self.pkg_path.set(filename)
            
            # Auto-set output path if not set
            if not self.output_path.get():
                pkg_file = pathlib.Path(filename)
                # Extract package name from filename
                pkg_name = pkg_file.stem
                # Remove common suffixes
                for suffix in ['.x86_64', '.amd64', '.aarch64', '.noarch', '.i686']:
                    if pkg_name.endswith(suffix):
                        pkg_name = pkg_name[:-len(suffix)]
                        break
                # Remove version patterns
                parts = pkg_name.rsplit('-', 2)
                if len(parts) >= 2:
                    pkg_name = parts[0]
                
                output_file = pkg_file.parent / f"{pkg_name}.AppImage"
                self.output_path.set(str(output_file))
    
    def browse_output(self):
        filename = filedialog.asksaveasfilename(
            title="Save AppImage As",
            defaultextension=".AppImage",
            filetypes=[
                ("AppImage files", "*.AppImage"),
                ("All files", "*.*")
            ]
        )
        if filename:
            self.output_path.set(filename)
    
    def clear_log(self):
        self.log_text.delete(1.0, tk.END)
    
    def log(self, message, tag=None):
        """Thread-safe logging to text widget"""
        def _log():
            self.log_text.insert(tk.END, message + "\n", tag)
            self.log_text.see(tk.END)
            self.log_text.update_idletasks()
        
        self.root.after(0, _log)
    
    def run_conversion(self):
        """Run distport conversion in background thread"""
        # Validate inputs
        if not self.pkg_path.get():
            messagebox.showerror("Error", "Please select a package file")
            return
        
        pkg_file = pathlib.Path(self.pkg_path.get())
        if not pkg_file.exists():
            messagebox.showerror("Error", "Package file does not exist")
            return
        
        if not self.output_path.get():
            messagebox.showerror("Error", "Please specify output AppImage path")
            return
        
        if self.running:
            messagebox.showwarning("Warning", "Conversion already in progress")
            return
        
        # Disable button
        self.running = True
        self.run_button.config(state="disabled", text="Converting...")
        self.clear_log()
        
        # Run in background thread
        thread = threading.Thread(target=self._run_conversion_thread, daemon=True)
        thread.start()
    
    def _run_conversion_thread(self):
        """Background thread for conversion"""
        try:
            # Find distport.py
            script_dir = pathlib.Path(__file__).parent
            distport_script = script_dir / "distport.py"
            
            if not distport_script.exists():
                self.log("❌ Error: distport.py not found in script directory", "error")
                self._conversion_finished(False)
                return
            
            # Build command
            cmd = [
                sys.executable,
                str(distport_script),
                self.pkg_path.get(),
                "--target", self.target.get(),
                "--output", self.output_path.get()
            ]
            
            self.log(f"Running: {' '.join(cmd)}", "info")
            self.log("=" * 80, "separator")
            
            # Run subprocess with live output
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                universal_newlines=True
            )
            
            # Stream output
            for line in iter(process.stdout.readline, ''):
                if line:
                    self.log(line.rstrip())
            
            process.wait()
            
            self.log("=" * 80, "separator")
            
            if process.returncode == 0:
                self.log("✅ Conversion completed successfully!", "success")
                output_file = pathlib.Path(self.output_path.get())
                if output_file.exists():
                    self.log(f"AppImage created: {output_file}", "success")
                    self.log(f"Size: {output_file.stat().st_size / 1024 / 1024:.2f} MB", "info")
                    
                    # Ask if user wants to make executable
                    def ask_chmod():
                        if messagebox.askyesno(
                            "Success", 
                            f"AppImage created successfully!\n\nMake {output_file.name} executable?"
                        ):
                            try:
                                output_file.chmod(0o755)
                                self.log(f"Made executable: chmod +x {output_file.name}", "success")
                            except Exception as e:
                                self.log(f"Failed to chmod: {e}", "error")
                    
                    self.root.after(0, ask_chmod)
                
                self._conversion_finished(True)
            else:
                self.log(f"❌ Conversion failed with exit code {process.returncode}", "error")
                self._conversion_finished(False)
                
        except Exception as e:
            self.log(f"❌ Unexpected error: {e}", "error")
            import traceback
            self.log(traceback.format_exc(), "error")
            self._conversion_finished(False)
    
    def _conversion_finished(self, success):
        """Re-enable UI after conversion"""
        def _finish():
            self.running = False
            self.run_button.config(state="normal", text="Convert to AppImage")
            
            if not success:
                messagebox.showerror(
                    "Conversion Failed", 
                    "Conversion failed. Check the log for details."
                )
        
        self.root.after(0, _finish)

def main():
    root = tk.Tk()
    app = DistportGUI(root)
    root.mainloop()

if __name__ == "__main__":
    main()
