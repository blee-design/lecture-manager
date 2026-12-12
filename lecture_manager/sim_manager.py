import os
from .db import get_connection
from .utils import print_colored, COLORS, color_text

DEFAULT_SIM_BRANDS = ['NTC', 'NCELL', 'SMART', 'SKY']


def get_sim_brands():
    """Load configured SIM brands from app_config (normalized uppercase)."""
    from .app_config import get_setting
    raw = get_setting("sim_brands", DEFAULT_SIM_BRANDS)
    brands = [str(b).strip().upper() for b in (raw or []) if str(b).strip()]
    return brands or list(DEFAULT_SIM_BRANDS)


def _pick_brand(current=None):
    """Unified brand picker for add_sim and update_sim (number or name)."""
    brands = get_sim_brands()
    print("\n  Brands:")
    for i, b in enumerate(brands, 1):
        marker = " (current)" if b == current else ""
        print(f"    {i}. {b}{marker}")

    prompt = (
        f"Brand [{current}] (1-{len(brands)} or name, Enter to keep): "
        if current else f"Brand (1-{len(brands)} or name): "
    )
    while True:
        raw = input(color_text(prompt, COLORS.MAGENTA)).strip()
        if not raw and current is not None:
            return current
        if raw.isdigit() and 1 <= int(raw) <= len(brands):
            return brands[int(raw) - 1]
        upper = raw.upper()
        if upper in brands:
            return upper
        print_colored(f"[!] Invalid brand. Choose 1-{len(brands)} or: {', '.join(brands)}", COLORS.RED)

def sim_menu():
    while True:
        print("\n" + "═" * 50)
        print_colored("  📱 SIM DETAILS MANAGER", COLORS.CYAN, bold=True)
        print("═" * 50)
        print("  1. Add a new SIM")
        print("  2. View all SIMs")
        print("  3. Search SIMs")
        print("  4. Update a SIM")
        print("  5. Delete a SIM")
        print("  0. Return to main menu")
        print("═" * 50)
        choice = input(color_text("Choose (0-5): ", COLORS.MAGENTA)).strip()

        if choice == '0': break
        elif choice == '1': add_sim()
        elif choice == '2': view_sims()
        elif choice == '3': search_sims()
        elif choice == '4': update_sim()
        elif choice == '5': delete_sim()
        else: print_colored("[!] Invalid choice.", COLORS.RED)
        input("\nPress Enter to continue...")

def add_sim():
    print("\n" + "─" * 40)
    print_colored("  ADD NEW SIM", COLORS.GREEN, bold=True)
    print("─" * 40)

    cell = input(color_text("Cell Number: ", COLORS.MAGENTA)).strip()
    if not cell: return

    sec_code = input(color_text("Security Code (8 digits): ", COLORS.MAGENTA)).strip() or "00000000"
    pin1 = input(color_text("PIN 1: ", COLORS.MAGENTA)).strip() or None
    pin2 = input(color_text("PIN 2 (optional): ", COLORS.MAGENTA)).strip() or None
    puk1 = input(color_text("PUK 1 (8 digits): ", COLORS.MAGENTA)).strip() or "00000000"
    puk2 = input(color_text("PUK 2 (8 digits, optional): ", COLORS.MAGENTA)).strip() or "00000000"

    brand = _pick_brand()

    owner = input(color_text("Owner Name: ", COLORS.MAGENTA)).strip() or "UNKNOWN"
    user = input(color_text("User Name: ", COLORS.MAGENTA)).strip() or "UNKNOWN"

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            INSERT INTO sim_details
            (cell_number, security_code, pin_1, pin_2, puk_1, puk_2, brand, owner, `user`)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (cell, sec_code, pin1, pin2, puk1, puk2, brand, owner, user))
        conn.commit()
        print_colored(f"[✓] SIM {cell} added successfully.", COLORS.GREEN)
    except Exception as e:
        print_colored(f"[!] Error adding SIM: {e}", COLORS.RED)
    finally:
        cursor.close()
        conn.close()

def view_sims():
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM sim_details ORDER BY brand, owner")
    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    if not rows:
        print_colored("[i] No SIMs found.", COLORS.YELLOW)
        return

    print("\n" + "═" * 60)
    print_colored(f"  📱 ALL SIMS ({len(rows)} found)", COLORS.CYAN, bold=True)
    print("═" * 60)

    for r in rows:
        # Handle None values safely
        cell = str(r.get('cell_number') or '—')
        brand = str(r.get('brand') or '—')
        owner = str(r.get('owner') or '—')[:18]
        user = str(r.get('user') or '—')[:18]
        sec = str(r.get('security_code') or '00000000').zfill(8)
        pin1 = str(r.get('pin_1') or '—')
        pin2 = str(r.get('pin_2') or '—')
        puk1 = str(r.get('puk_1') or '00000000').zfill(8)
        puk2 = str(r.get('puk_2') or '00000000').zfill(8)

        added = r['date'].strftime('%Y-%m-%d') if r.get('date') else '—'
        updated = r['updated_on'].strftime('%Y-%m-%d') if r.get('updated_on') else '—'

        print(color_text(f"  ┌─── 📱 SIM ID: {r['id']} ─────────────────────────────────────┐", COLORS.CYAN))
        print(color_text("  │ ", COLORS.CYAN) + f"📞 {color_text('Number:', COLORS.YELLOW)} {cell:<15} " + color_text("│", COLORS.CYAN) + f" 📶 {color_text('Brand:', COLORS.YELLOW)} {brand}")
        print(color_text("  │ ", COLORS.CYAN) + f"👤 {color_text('Owner :', COLORS.YELLOW)} {owner:<15} " + color_text("│", COLORS.CYAN) + f" 👥 {color_text('User :', COLORS.YELLOW)} {user}")
        print(color_text("  │ ", COLORS.CYAN) + f"📅 {color_text('Added :', COLORS.YELLOW)} {added:<15} " + color_text("│", COLORS.CYAN) + f" 🔄 {color_text('Updt :', COLORS.YELLOW)} {updated}")
        print(color_text("  ├─── 🔐 SECURITY ───────────────────────────────────────────┤", COLORS.CYAN))
        print(color_text("  │ ", COLORS.CYAN) + f"🔑 {color_text('PIN 1 :', COLORS.YELLOW)} {pin1:<10} " + color_text("│", COLORS.CYAN) + f" 🔑 {color_text('PIN 2 :', COLORS.YELLOW)} {pin2}")
        print(color_text("  │ ", COLORS.CYAN) + f"🔓 {color_text('PUK 1 :', COLORS.YELLOW)} {puk1:<10} " + color_text("│", COLORS.CYAN) + f" 🔓 {color_text('PUK 2 :', COLORS.YELLOW)} {puk2}")
        print(color_text("  │ ", COLORS.CYAN) + f"🛡️  {color_text('SEC   :', COLORS.YELLOW)} {sec}")
        print(color_text("  └──────────────────────────────────────────────────────────┘", COLORS.CYAN))
        print()

def search_sims():
    query = input(color_text("Search by Cell, Owner, or Brand: ", COLORS.MAGENTA)).strip()
    if not query: return

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    like = f"%{query}%"
    cursor.execute("""
        SELECT * FROM sim_details
        WHERE cell_number LIKE %s OR owner LIKE %s OR `user` LIKE %s OR brand LIKE %s
    """, (like, like, like, like))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    if not rows:
        print_colored("[i] No matches found.", COLORS.YELLOW)
        return

    print(f"\n  " + color_text(f"Found {len(rows)} match(es):", COLORS.GREEN, bold=True))

    for r in rows:
        cell = str(r.get('cell_number') or '—')
        brand = str(r.get('brand') or '—')
        owner = str(r.get('owner') or '—')[:18]
        user = str(r.get('user') or '—')[:18]
        sec = str(r.get('security_code') or '00000000').zfill(8)
        pin1 = str(r.get('pin_1') or '—')
        pin2 = str(r.get('pin_2') or '—')
        puk1 = str(r.get('puk_1') or '00000000').zfill(8)
        puk2 = str(r.get('puk_2') or '00000000').zfill(8)

        added = r['date'].strftime('%Y-%m-%d') if r.get('date') else '—'
        updated = r['updated_on'].strftime('%Y-%m-%d') if r.get('updated_on') else '—'

        print(color_text(f"  ┌─── 📱 SIM ID: {r['id']} ─────────────────────────────────────┐", COLORS.CYAN))
        print(color_text("  │ ", COLORS.CYAN) + f"📞 {color_text('Number:', COLORS.YELLOW)} {cell:<15} " + color_text("│", COLORS.CYAN) + f" 📶 {color_text('Brand:', COLORS.YELLOW)} {brand}")
        print(color_text("  │ ", COLORS.CYAN) + f"👤 {color_text('Owner :', COLORS.YELLOW)} {owner:<15} " + color_text("│", COLORS.CYAN) + f" 👥 {color_text('User :', COLORS.YELLOW)} {user}")
        print(color_text("  │ ", COLORS.CYAN) + f"📅 {color_text('Added :', COLORS.YELLOW)} {added:<15} " + color_text("│", COLORS.CYAN) + f" 🔄 {color_text('Updt :', COLORS.YELLOW)} {updated}")
        print(color_text("  ├─── 🔐 SECURITY ───────────────────────────────────────────┤", COLORS.CYAN))
        print(color_text("  │ ", COLORS.CYAN) + f"🔑 {color_text('PIN 1 :', COLORS.YELLOW)} {pin1:<10} " + color_text("│", COLORS.CYAN) + f" 🔑 {color_text('PIN 2 :', COLORS.YELLOW)} {pin2}")
        print(color_text("  │ ", COLORS.CYAN) + f"🔓 {color_text('PUK 1 :', COLORS.YELLOW)} {puk1:<10} " + color_text("│", COLORS.CYAN) + f" 🔓 {color_text('PUK 2 :', COLORS.YELLOW)} {puk2}")
        print(color_text("  │ ", COLORS.CYAN) + f"🛡️  {color_text('SEC   :', COLORS.YELLOW)} {sec}")
        print(color_text("  └──────────────────────────────────────────────────────────┘", COLORS.CYAN))
        print()

def update_sim():
    identifier = input(color_text("Enter DB ID or Cell Number to update: ", COLORS.MAGENTA)).strip()
    if not identifier: return

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)

    if identifier.isdigit():
        cursor.execute("SELECT * FROM sim_details WHERE id = %s", (identifier,))
    else:
        cursor.execute("SELECT * FROM sim_details WHERE cell_number = %s", (identifier,))

    row = cursor.fetchone()
    if not row:
        print_colored("[!] SIM not found.", COLORS.RED)
        cursor.close(); conn.close(); return

    sim_id = row['id']

    while True:
        # Re-fetch to show the freshest data after each update
        cursor.execute("SELECT * FROM sim_details WHERE id = %s", (sim_id,))
        row = cursor.fetchone()

        print("\n" + "═" * 50)
        print_colored(f"  UPDATE SIM (ID: {row['id']})", COLORS.CYAN, bold=True)
        print("═" * 50)
        print(f"  1. Cell Number   : {row['cell_number']}")
        print(f"  2. Brand         : {row['brand']}")
        print(f"  3. Owner         : {row['owner']}")
        print(f"  4. User          : {row['user']}")
        print(f"  5. Security Code : {row['security_code']}")
        print(f"  6. PIN 1         : {row['pin_1']}")
        print(f"  7. PIN 2         : {row['pin_2']}")
        print(f"  8. PUK 1         : {row['puk_1']}")
        print(f"  9. PUK 2         : {row['puk_2']}")
        print("  0. Finish / Exit")
        print("═" * 50)

        choice = input(color_text("Choose field to update (0-9): ", COLORS.MAGENTA)).strip()

        if choice == '0':
            break

        field_map = {
            '1': 'cell_number', '2': 'brand', '3': 'owner', '4': 'user',
            '5': 'security_code', '6': 'pin_1', '7': 'pin_2', '8': 'puk_1', '9': 'puk_2'
        }

        if choice not in field_map:
            print_colored("[!] Invalid choice.", COLORS.RED)
            continue

        field = field_map[choice]
        current_val = row.get(field)

        if field == 'brand':
            new_val = _pick_brand(current=current_val)
        else:
            # Display current value
            display_val = current_val if current_val is not None else "(empty)"
            new_val = input(color_text(f"New {field.replace('_', ' ').title()} [{display_val}]: ", COLORS.MAGENTA)).strip()

            if new_val == '':
                print_colored("[i] No change made.", COLORS.YELLOW)
                continue

            # Convert numeric fields to integers to avoid database type errors
            if field in ('security_code', 'pin_1', 'pin_2', 'puk_1', 'puk_2') and new_val.isdigit():
                new_val = int(new_val)

        if str(current_val) == str(new_val):
            print_colored("[i] Value is identical. No DB change made.", COLORS.BLUE)
            continue

        # Apply update
        col_expr = f"`{field}`" if field == 'user' else field
        try:
            cursor.execute(f"UPDATE sim_details SET {col_expr} = %s WHERE id = %s", (new_val, sim_id))
            conn.commit()
            if cursor.rowcount > 0:
                print_colored(f"[✓] {field.replace('_', ' ').title()} updated.", COLORS.GREEN)
            else:
                print_colored("[!] Database did not register a change.", COLORS.YELLOW)
        except Exception as e:
            print_colored(f"[!] Error updating {field}: {e}", COLORS.RED)

    cursor.close()
    conn.close()

def delete_sim():
    identifier = input(color_text("Enter DB ID or Cell Number to delete: ", COLORS.MAGENTA)).strip()
    if not identifier: return

    confirm = input(color_text(f"Are you sure you want to delete '{identifier}'? (y/n): ", COLORS.RED)).strip().lower()
    if confirm != 'y': return

    conn = get_connection()
    cursor = conn.cursor()

    if identifier.isdigit():
        cursor.execute("DELETE FROM sim_details WHERE id = %s", (identifier,))
    else:
        cursor.execute("DELETE FROM sim_details WHERE cell_number = %s", (identifier,))
    conn.commit()
    if cursor.rowcount > 0:
        print_colored("[✓] SIM deleted.", COLORS.GREEN)
    else:
        print_colored("[!] SIM not found.", COLORS.RED)
    cursor.close()
    conn.close()
