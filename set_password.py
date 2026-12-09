"""
Sets the password the phone uses to log in to the agents app.

    python set_password.py

Only a salted hash is stored, in config/server.yaml. Restart server.py after changing it.
"""

import getpass

from engine.web_server import CONFIG_PATH, save_password

MIN_LENGTH = 10


def main():
    while True:
        first = getpass.getpass("New password (at least 10 characters): ")
        if len(first) < MIN_LENGTH:
            print("Too short.")
            continue
        if getpass.getpass("Again: ") != first:
            print("Passwords do not match.")
            continue
        break
    save_password(first)
    print(f"Saved to {CONFIG_PATH}. Restart server.py for it to take effect.")


if __name__ == "__main__":
    main()
