import os
import subprocess

headline = os.environ.get("HEADLINE", "").replace('"', "'")
date = os.environ.get("DATE", "")
script = f'display notification "{headline}" with title "AI/ML digest ready" subtitle "{date}"'
subprocess.run(["osascript", "-e", script], check=True)
