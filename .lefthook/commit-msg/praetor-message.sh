#!/bin/sh
# SPDX-License-Identifier: EUPL-1.2
# The commit-msg job of lefthook.yml. Lefthook hands this script what git hands the hook: $1 is
# the file of the message being committed. The engine the repository pins judges that file
# (.config/lefthook/engine.sh). praetorctl adopt writes this file and refreshes an unedited one.
# Lefthook before 2.2.4 cuts a path at its blanks: parts that name a file together are that file.
set -eu                                                     #
[ "$#" -lt 2 ] || [ ! -f "$*" ] || set -- "$*"              #
exec sh .config/lefthook/engine.sh forge check-message "$1" #
