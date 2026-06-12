#!/usr/bin/env bash
# Creates a source tarball suitable for rpmbuild.
# Vendors Go modules so the RPM build needs no network for Go deps.
# Note: GOTOOLCHAIN=auto is still needed if system Go < 1.25.
set -euo pipefail

VERSION="${1:-1.0}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SOURCE_DIR="$(dirname "$SCRIPT_DIR")"
TARNAME="whatsapp-claude-$VERSION"
OUTDIR="$SCRIPT_DIR"
WORKDIR="$(mktemp -d)"

trap 'rm -rf "$WORKDIR"' EXIT

echo "Building tarball $TARNAME.tar.gz..."

STAGING="$WORKDIR/$TARNAME"
mkdir -p "$STAGING"

# Clone whatsapp-mcp (or copy if already present)
if [[ -d "$SOURCE_DIR/whatsapp-mcp/.git" ]]; then
    echo "  Copying whatsapp-mcp from $SOURCE_DIR/whatsapp-mcp..."
    git -C "$SOURCE_DIR/whatsapp-mcp" archive HEAD | tar -x -C "$STAGING" --one-top-level=whatsapp-mcp
else
    echo "  Cloning whatsapp-mcp..."
    git clone --depth=1 https://github.com/rmetrich/whatsapp-mcp.git "$STAGING/whatsapp-mcp"
fi

# Vendor Go dependencies so rpmbuild needs no network for modules
echo "  Vendoring Go modules (may download Go 1.25 via GOTOOLCHAIN=auto)..."
cd "$STAGING/whatsapp-mcp/whatsapp-bridge"
GOTOOLCHAIN=auto GOSUMDB=sum.golang.org go mod vendor
echo "  Go modules vendored."

# Copy our scripts and packaging files
cd "$SOURCE_DIR"
cp wa_bridge.py wa_monitor.py "$STAGING/"
cp -r packaging "$STAGING/"

# Create tarball
cd "$WORKDIR"
tar czf "$OUTDIR/$TARNAME.tar.gz" "$TARNAME"

echo "Created: $OUTDIR/$TARNAME.tar.gz"
ls -lh "$OUTDIR/$TARNAME.tar.gz"
