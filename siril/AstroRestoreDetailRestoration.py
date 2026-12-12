"""Open the DetailRestoration panel for the AstroRestore engine."""

import sys
from AstroRestoreSiril import main


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], product="detail"))
