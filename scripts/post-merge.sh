#!/bin/bash
set -e

echo "=== Post-merge setup ==="

# Install Python dependencies
echo "Installing Python dependencies..."
pip install -r buildhomer/requirements.txt --quiet

# Install and build frontend
echo "Installing frontend dependencies..."
npm --prefix buildhomer-predictor install --silent
echo "Building frontend..."
npm --prefix buildhomer-predictor run build --silent

echo "=== Post-merge setup complete ==="
