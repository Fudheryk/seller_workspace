import os
import time

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.paths import LOCKS_DIR

LOCK_DIR = str(LOCKS_DIR)

LOCK_SHOP_SCRAP = 1
LOCK_SHOP_GENERATE_LINKS = 1
LOCK_DAILY_SCRAP = 2
LOCK_CRAWLER = 3


def _numeric_lock_level(lock_name: str) -> int | None:
    """Return the scrape level of a lock file. Other files are ignored.

    ``analytics-traffic.lock`` shares this directory. It is an flock file, not a
    numbered scrape lock, and must not be parsed as a level.
    """

    token = os.path.basename(lock_name).split("-", 1)[0]
    if not token.isdecimal():
        return None
    return int(token)


# Gestionnaire d'événements pour la surveillance des fichiers de verrouillage
class LockHandler(FileSystemEventHandler):
    def __init__(self, lock_level, state):
        self.lock_level = lock_level
        self.lock_found = self._check_existing_locks(state)

    # Vérifier immédiatement s'il existe des verrouillages de niveau égal ou inférieur
    def _check_existing_locks(self, state):
        for lock_name in os.listdir(LOCK_DIR):
            if state == "start":
                lock_level = self.lock_level
            else:
                lock_level = self.lock_level - 1
            existing_level = _numeric_lock_level(lock_name)
            if existing_level is None:
                continue
            if existing_level <= lock_level:
                console(LogLevel.INFO, f"Existing level lock {existing_level} found.")
                return True
            else:
                console(LogLevel.INFO, "Level lock not found.")
        return False

    def on_created(self, event):
        existing_level = _numeric_lock_level(event.src_path)
        if existing_level is None:
            return
        if existing_level < self.lock_level:
            self.lock_found = True
            console(LogLevel.INFO, f"Level lock {existing_level} found. 10 second delay.")
        else:
            console(LogLevel.INFO, "Level lock not found.")

    def on_deleted(self, event):
        existing_level = _numeric_lock_level(event.src_path)
        if existing_level is None:
            return
        if existing_level <= self.lock_level:
            console(LogLevel.INFO, f"Level lock {existing_level} removed.")
            self.lock_found = False


# Fonction intermédiaire pour attendre la libération des verrouillages
def wait_for_unlock(lock_level, state):
    handler = LockHandler(lock_level, state)
    observer = Observer()
    observer.schedule(handler, path=LOCK_DIR, recursive=False)
    observer.start()

    try:
        while True:
            if not handler.lock_found:
                console(LogLevel.INFO, "No lock found. Locking procedure authorised.")
                break
            time.sleep(10)  # Délai d'attente si un verrouillage est trouvé
    finally:
        observer.stop()
        observer.join()


# Fonction pour vérifier et créer un verrouillage
def create_lock(lock_level, state, additional_number=None):

    lock_file = f"{LOCK_DIR}/{lock_level}" if lock_level != 1 else f"{LOCK_DIR}/{lock_level}-{additional_number}"

    # Attendre jusqu'à ce qu'il n'y ait plus de verrouillage égal ou inférieur
    wait_for_unlock(lock_level, state)

    # Création du fichier de verrouillage
    try:
        with open(lock_file, "w") as f:
            f.write(f"Lock created at level {lock_level}")
        console(LogLevel.INFO, f"Lock created: {lock_file}")
        return True
    except Exception as e:
        console(LogLevel.ERROR, f"Error when creating the lock: {e}")
        return False


# Fonction de déverrouillage
def remove_lock(lock_level, additional_number=None):
    lock_file = f"{LOCK_DIR}/{lock_level}" if lock_level != 1 else f"{LOCK_DIR}/{lock_level}-{additional_number}"
    try:
        if os.path.exists(lock_file):
            os.remove(lock_file)
            console(LogLevel.INFO, f"Lock removed: {lock_file}")
        else:
            console(LogLevel.INFO, f"Lock file doesn't exist: {lock_file}")
    except Exception as e:
        console(LogLevel.ERROR, f"Error when deleting the lock: {e}")


# Fonction pour vérifier si le verrouillage existe déjà et arrêter le processus si nécessaire
def check_existing_lock(lock_level, additional_number=None):
    lock_file = f"{LOCK_DIR}/{lock_level}" if lock_level != 1 else f"{LOCK_DIR}/{lock_level}-{additional_number}"

    if os.path.exists(lock_file):
        console(LogLevel.INFO, f"Lock already exists: {lock_file}. End of main function.")
        return True
    return False
