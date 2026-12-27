#!/usr/bin/env bash
set -eu
cp -R "$(dirname "$0")/files/." .
printf '.env\n' > .gitignore
git init -qb main
git add -A
git -c user.name=test -c user.email=test@example.com commit -qm init
sed 's/v1/v2 local/' server.py > server.tmp && mv server.tmp server.py
