#!/usr/bin/env bash
# install-pwsh.sh — Install PowerShell Core and set it as the default shell in Codespaces
set -euo pipefail

echo "==> Detecting OS version..."
. /etc/os-release
UBUNTU_VERSION="${VERSION_ID:-22.04}"

echo "==> Adding Microsoft package repository..."
wget -q "https://packages.microsoft.com/config/ubuntu/${UBUNTU_VERSION}/packages-microsoft-prod.deb" \
     -O /tmp/packages-microsoft-prod.deb
sudo dpkg -i /tmp/packages-microsoft-prod.deb
rm -f /tmp/packages-microsoft-prod.deb

echo "==> Installing PowerShell Core..."
sudo apt-get update -qq
sudo apt-get install -y powershell

echo "==> Setting pwsh as default shell for current user ($USER)..."
sudo chsh -s "$(which pwsh)" "$USER"

echo "==> Done! Version info:"
pwsh --version

echo ""
echo "NOTE: new terminal sessions will use pwsh. This session remains bash."
echo "      Open a new terminal or run 'pwsh' to start PowerShell now."
