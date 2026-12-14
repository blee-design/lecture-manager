#!/usr/bin/env python3

import subprocess
import sys
import os
from setuptools import setup, find_packages
from setuptools.command.install import install

class InstallWithDependencies(install):
    """Custom install command that also installs Deno and beep if not present."""
    def run(self):
        install.run(self)
        self.install_deno()
        self.install_beep()

    def install_deno(self):
        try:
            subprocess.run(['deno', '--version'], capture_output=True, check=True)
            print("✅ Deno is already installed.")
            return
        except (subprocess.CalledProcessError, FileNotFoundError):
            print("⚠️  Deno not found. Installing Deno...")
            install_script = 'curl -fsSL https://deno.land/install.sh | sh'
            try:
                subprocess.run(install_script, shell=True, check=True)
                print("✅ Deno installed successfully.")
                print("   Please restart your terminal or run: export PATH=\"$HOME/.deno/bin:$PATH\"")
            except subprocess.CalledProcessError as e:
                print(f"❌ Failed to install Deno: {e}")
                print("   Please install manually: https://deno.land/#installation")

    def install_beep(self):
        """Check for 'beep' command; if missing, ask to install via apt."""
        try:
            subprocess.run(['beep', '--version'], capture_output=True, check=True)
            print("✅ 'beep' is already installed.")
            return
        except (subprocess.CalledProcessError, FileNotFoundError):
            print("⚠️  'beep' command not found.")

        # Only attempt apt installation on Debian/Ubuntu
        if not os.path.exists('/usr/bin/apt'):
            print("ℹ️  'beep' not available. The Pomodoro timer will use other fallback sounds.")
            print("   For better sound, install 'beep' manually (apt install beep) or enable terminal bell.")
            return

        print("   'beep' is recommended for audible notifications.")
        answer = input("   Do you want to install 'beep' using apt? (y/N): ").strip().lower()
        if answer != 'y':
            print("   Skipping beep installation. You can install it later with: sudo apt install beep")
            return

        try:
            subprocess.run(['sudo', 'apt', 'install', '-y', 'beep'], check=True)
            print("✅ 'beep' installed successfully.")
            # Note: beep may require special permissions; you may need to add user to 'audio' group
            print("   If 'beep' doesn't work, try: sudo usermod -aG audio $USER")
        except subprocess.CalledProcessError as e:
            print(f"❌ Failed to install beep: {e}")
            print("   Please install manually: sudo apt install beep")
        except Exception as e:
            print(f"❌ Unexpected error: {e}")

# Read README
with open("README.md", "r", encoding="utf-8") as fh:
    long_description = fh.read()

setup(
    name="lecture-manager",
    version="2083.08.26-01",                     # bumped version
    description="Unified media manager for YouTube lectures, Facebook content, Instapaper offline reading, question bank, and Pomodoro timer",
    long_description=long_description,
    long_description_content_type="text/markdown",
    author="Udaya Raj Joshi",
    author_email="udayarajjoshi@gmail.com",
    url="https://github.com/blee-design/lecture-manager",
    include_package_data=True,
    packages=find_packages(),
    install_requires=[
        # Core database and media
        "mysql-connector-python>=8.0.0",
        "yt-dlp>=2023.0.0",
        "flask>=2.0.0",
        "browser-cookie3>=0.1.0",
        "bgutil-ytdlp-pot-provider>=0.0.1",
        "requests>=2.25.0",
        "gallery-dl>=1.20.0",
        "ffmpeg-python>=0.2.0",
        "curl-cffi>=0.5.0",
        "tinycss2",

        # YouTube upload
        "google-api-python-client>=2.0.0",
        "google-auth-oauthlib>=0.4.0",
        "tqdm>=4.60.0",

        # HTML/text processing & PDF question paper export
        "beautifulsoup4>=4.9.0",
        "html2text>=2020.1.16",
        "tabulate>=0.8.9",
        "bleach>=6.0.0",                 # HTML sanitisation for exports
        "weasyprint>=60.0",              # Vector text-based PDF exam paper export

        # Article extraction (Instapaper offline reader)
        "readability-lxml>=0.8.1",
        "lxml>=4.9.0",

        # OAuth for Instapaper Full API
        "requests-oauthlib>=1.3.0",

        # Pomodoro UI & analytics charts
        "customtkinter>=5.2.0",
        "matplotlib>=3.0.0",
        "numpy>=1.20.0",

        # Build modules
        "build",
        "twine",

        # Optional: for domain extraction in tags (if you implement auto-tagging)
        "tldextract>=3.0.0",

        # Checking indention of whole project
        "ruff",
        "pycodestyle",

        # Test
        'pytest',
        "pytest-mock",
        "pytest-cov",
    ],
    extras_require={
        "dev": ["pytest", "black", "flake8"],
    },
    entry_points={
        "console_scripts": [
            "lecture-manager = lecture_manager.main:main",
        ],
    },
    cmdclass={
        'install': InstallWithDependencies,
    },
    python_requires=">=3.8",
    classifiers=[
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "License :: OSI Approved :: MIT License",
        "Operating System :: POSIX :: Linux",
        "Operating System :: Microsoft :: Windows",
        "Operating System :: MacOS",
        "Environment :: Console",
        "Environment :: Web Environment",
        "Framework :: Flask",
        "Topic :: Education",
        "Topic :: Multimedia :: Video",
        "Topic :: Office/Business",
    ],
)
