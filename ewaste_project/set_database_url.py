#!/usr/bin/env python3
"""
set_database_url.py - put your Supabase connection string into .env safely, then test it.

    python set_database_url.py

1. In Supabase: your project -> Connect -> Session pooler -> copy the URI
   (it looks like postgresql://postgres.<project-ref>:[YOUR-PASSWORD]@aws-0-<region>.pooler.supabase.com:5432/postgres)
2. Paste it when asked, then type your database password (it is hidden while you type).

The password is URL-encoded for you, written only to .env (which git ignores), and never printed.
"""
import getpass
import os
import re
import sys
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.join(HERE, ".env")
PATTERN = re.compile(r"^postgres(?:ql)?://postgres\.([a-z0-9]{15,30}):(.*)@([a-z0-9.-]+\.pooler\.supabase\.com):(\d+)/(\w+)(?:\?.*)?$")


def read_clipboard():
    """The Windows clipboard's text, read without displaying it."""
    import subprocess
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                             capture_output=True, text=True, timeout=15).stdout
    except Exception:
        return ""
    return (out or "").strip()


def explain(uri):
    """Say what is wrong with a pasted string, without echoing the password."""
    if not uri:
        return "Nothing was pasted. Copy the line first (copy icon in Supabase), then paste with Ctrl+V or right-click."
    if not re.match(r"^postgres(ql)?://", uri):          # never echo what was pasted: it may be the password
        if "://" not in uri and " " not in uri and len(uri) < 80:
            return ("That looks like a password, not the connection line. Paste the connection line first "
                    "(it starts with postgresql://); the script asks for the password afterwards.")
        return "It should start with postgresql:// - you may have copied the wrong thing."
    if re.search(r"@db\.[a-z0-9]+\.supabase\.co", uri):
        return ("That is the 'Direct connection' string (db.<ref>.supabase.co). In the Direct tab, change Method to "
                "'Session pooler' - its string contains .pooler.supabase.com.")
    if "pooler.supabase.com" not in uri:
        return "It doesn't contain .pooler.supabase.com - copy the string shown for the Session pooler."
    if not re.match(r"^postgres(ql)?://postgres\.", uri):
        return "The user name should be postgres.<project-ref> (with a dot and your project ref) - copy the Session pooler string."
    return "The format is unusual. Copy the Session pooler string again exactly as Supabase shows it."


def main():
    if len(sys.argv) == 3:            # python set_database_url.py <project-ref> <pooler-host>  -> only the password is asked
        uri = f"postgresql://postgres.{sys.argv[1]}:x@{sys.argv[2]}:5432/postgres"
    else:
        print(__doc__.split("\n\n")[2])
        uri = input("Paste the Session pooler URI and press Enter:\n> ").strip().strip('"').strip("'")
    if uri.upper().startswith("DATABASE_URL="):
        uri = uri.split("=", 1)[1].strip()
    m = PATTERN.match(uri)
    if not m:
        sys.exit("\nNot saved: " + explain(uri) + "\nRun  python set_database_url.py  again when you have the right line.")
    ref, _, host, port, dbname = m.groups()
    if ref == "abcdefghijklmnop":
        sys.exit("\nThat's the example from the instructions, not your project. Copy the URI from your own project's Connect panel.")
    if port != "5432":
        print(f"\nNote: port {port} is the Transaction pooler. The app is set up for the Session pooler (port 5432).")
    pw = getpass.getpass("\nCopy your DATABASE password in Supabase, then just press Enter here to use the clipboard\n"
                         "(or type it - hidden - and press Enter): ").strip()
    if not pw or any(ord(ch) < 32 for ch in pw):      # nothing, or a Ctrl+V that arrived as a control character
        pw = read_clipboard()
        source = "clipboard"
    else:
        source = "typed"
    if not pw:
        sys.exit("No password found (clipboard empty) - nothing was changed.")
    if "://" in pw or len(pw) > 128:
        sys.exit("The clipboard holds something other than a password (e.g. the connection line). Copy the password and run again.")
    print(f"Using the {source} password ({len(pw)} characters).")
    url = f"postgresql://postgres.{ref}:{quote(pw, safe='')}@{host}:{port}/{dbname}"

    lines = open(ENV, encoding="utf-8-sig").read().splitlines() if os.path.exists(ENV) else []
    lines = [l for l in lines if not re.match(r"^\s*(DATABASE_URL\s*=|postgres(ql)?://)", l)]
    lines.insert(min(2, len(lines)), "DATABASE_URL=" + url)
    with open(ENV, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print(f"\nSaved to .env  (project {ref}, host {host}).")

    print("Testing the connection ...")
    try:
        import psycopg
        with psycopg.connect(url, connect_timeout=15) as con:
            v = con.execute("SHOW server_version").fetchone()[0]
        print(f"Connected. Postgres {v}. You're ready - tell Claude it's done.")
    except Exception as e:
        msg = str(e).replace(pw, "***").strip().splitlines()[0]
        print(f"Could not connect: {msg}")
        if "password authentication failed" in msg:
            print("-> Supabase rejected the password. If you reset it just now, wait 2 minutes and run this again (the pooler\n"
                  "   takes a moment to pick up a new password). Otherwise copy the current password and run again.")
        elif "not found" in msg:
            print("-> Supabase doesn't recognise the project/region. Copy the URI again from Connect -> Session pooler.")


if __name__ == "__main__":
    main()
