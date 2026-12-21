"""Entry point of Cardwright.exe: the same as `python -m cardwright.server`."""
import sys

from cardwright.server import main

main(sys.argv[1:])
