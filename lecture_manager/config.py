# File config.py

import os
import json
from .utils import color_text, print_colored, COLORS

CONFIG_FILE = os.path.expanduser("~/.lecture_manager_config.json")
db_config = None

def load_or_create_config():
    global db_config
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r') as f:
                db_config = json.load(f)
            print_colored("[✓] Loaded database configuration.", COLORS.GREEN)
            return
        except Exception as e:
            print_colored(f"[!] Error reading config: {e}. Will create new one.", COLORS.YELLOW)

    print("\n" + "═" * 50)
    print_colored("  DATABASE CONFIGURATION", COLORS.CYAN, bold=True)
    print("═" * 50)
    print("Please enter your MariaDB/MySQL connection details.")
    host = input(color_text("Host (default: localhost): ", COLORS.MAGENTA)).strip() or "localhost"
    database = input(color_text("Database name: ", COLORS.MAGENTA)).strip()
    user = input(color_text("Username: ", COLORS.MAGENTA)).strip()
    password = input(color_text("Password: ", COLORS.MAGENTA)).strip()
    port = input(color_text("Port (default: 3306): ", COLORS.MAGENTA)).strip() or "3306"

    if not database or not user:
        print_colored("[!] Database name and username are required.", COLORS.RED)
        exit(1)

    db_config = {
        'host': host,
        'database': database,
        'user': user,
        'password': password,
        'port': int(port)
    }

    try:
        with open(CONFIG_FILE, 'w') as f:
            json.dump(db_config, f, indent=2)
        print_colored(f"[✓] Configuration saved to {CONFIG_FILE}", COLORS.GREEN)
    except Exception as e:
        print_colored(f"[!] Failed to save config: {e}", COLORS.RED)

def edit_config():
    global db_config
    if db_config is None:
        db_config = {}

    fields = [
        ('host', 'Host', False),
        ('database', 'Database', False),
        ('user', 'User', False),
        ('password', 'Password', True),
        ('port', 'Port', False),
    ]

    while True:
        print("\n" + "═" * 50)
        print_colored("  EDIT DATABASE CONFIGURATION", COLORS.CYAN, bold=True)
        print("═" * 50)
        for idx, (key, label, is_secret) in enumerate(fields, 1):
            val = db_config.get(key, 3306 if key == 'port' else '')
            display = ("*" * len(str(val))) if (is_secret and val) else (str(val) if val != '' else '(empty)')
            print(f"  {idx}. {label:<9}: {color_text(display, COLORS.GREEN)}")
        print("  0. Back")

        choice = input(color_text("\nSelect field to edit (or 0): ", COLORS.MAGENTA)).strip()
        if choice in ('0', ''):
            break

        if not choice.isdigit() or not (1 <= int(choice) <= len(fields)):
            print_colored("[!] Invalid choice.", COLORS.RED)
            continue

        key, label, is_secret = fields[int(choice) - 1]
        cur_val = db_config.get(key, 3306 if key == 'port' else '')
        prompt_cur = "(hidden)" if is_secret else cur_val
        raw = input(color_text(f"New {label} [{prompt_cur}] (Enter to cancel): ", COLORS.MAGENTA)).strip()

        if raw == '':
            print_colored("No changes made.", COLORS.YELLOW)
            continue

        if key == 'port':
            try:
                new_val = int(raw)
                if not (1 <= new_val <= 65535):
                    raise ValueError
            except ValueError:
                print_colored("[!] Port must be an integer between 1 and 65535.", COLORS.RED)
                continue
        else:
            new_val = raw

        if new_val == cur_val:
            print_colored(f"No changes made ({label} is already set to that value).", COLORS.YELLOW)
            continue

        new_config = dict(db_config)
        new_config[key] = new_val
        try:
            with open(CONFIG_FILE, 'w') as f:
                json.dump(new_config, f, indent=2)
            db_config = new_config
            print_colored(f"[✓] {label} updated and saved.", COLORS.GREEN)
        except Exception as e:
            print_colored(f"[!] Failed to save config: {e}", COLORS.RED)
