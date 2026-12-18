# -*- coding: utf-8 -*-
import os
import sys

if sys.platform == "win32" and getattr(sys, "frozen", False):
    os.add_dll_directory(sys._MEIPASS)

from api.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
