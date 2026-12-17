"""Banner artwork version. (The holiday banner themes were removed: every banner is the same professional design.)

Bump VERSION whenever the banner artwork changes: the bot then re-draws every posted panel once with the new banners.
"""
from __future__ import annotations

import shutil

from .settings import ROOT

VERSION = 3

# old holiday-theme cache from earlier versions of the bot
shutil.rmtree(ROOT / "data" / "theme_cache", ignore_errors=True)
