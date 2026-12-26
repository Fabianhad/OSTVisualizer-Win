import os
import uuid


def create_file_beside(target: str, prefix: str) -> str:
    folder = os.path.dirname(os.path.abspath(target))
    path = os.path.join(folder, f"{prefix}{uuid.uuid4().hex[:8]}.tmp")
    with open(path, "xb"):
        return path
