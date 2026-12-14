"""Secret-looking file names: the one list mates' Python code refuses by.

The pattern is bin/qwen-ignored's SECRET_NAME (a test keeps the two the same), which also
covers bin/qwen-repo.sh `refuse_secret`'s names (.env, .env.*, *.pem, *.key, .credentials*).
"""
import re

SECRET_NAME = re.compile(r"""(?ix)( ^\.env | \.(pem|key|p12|pfx|kdbx|db|sqlite3?|db-wal|db-shm)$
    | ^id_(rsa|ed25519|ecdsa|dsa) | ^\.netrc$ | ^\.npmrc$ | ^\.pypirc$ | ^\.git-credentials$
    # whole words only, so tokenizer.py passes (owner decision, 2026-12-13): a word starts after a
    # non-alphanumeric or a lowercase-to-capital step (authToken) and ends the same way
    | (?: ^ | (?<=[^a-z0-9]) | (?<=[a-z])(?-i:(?=[A-Z])) )
      (?: tokens? | secrets? | credentials? | passwords? | passwd | passphrases?
        | (?:api|private|access|secret)[_-]?keys? )
      (?= $ | [^a-z0-9] | (?-i:[A-Z])) )""")


def secret_part(path):
    """The first part of `path` (a file or folder name) that looks like a secret, or None."""
    for part in str(path).split("/"):
        if part and SECRET_NAME.search(part):
            return part
    return None
