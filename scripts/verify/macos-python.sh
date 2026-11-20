#!/bin/bash
set -euo pipefail
test "$(uname -m)" = arm64
version=3.11.18
digest=9120e0a653868f6e3698d36cdd99e5a58903ec9469e448f21d98f7b16d8fa290
prefix="$HOME/.cache/filquora/cpython-$version"
if [[ ! -x "$prefix/bin/python3.11" ]]; then
 cd "$RUNNER_TEMP"
 curl --fail --location --retry 3 "https://www.python.org/ftp/python/$version/Python-$version.tar.xz" -o python-source.tar.xz
 echo "$digest  python-source.tar.xz" | shasum -a 256 -c -
 tar xf python-source.tar.xz
 cd "Python-$version"
 ./configure --prefix="$prefix" --with-openssl="$(brew --prefix openssl@3)" --with-openssl-rpath=auto --with-ensurepip=install
 make -j"$(sysctl -n hw.ncpu)"
 make install
fi
"$prefix/bin/python3.11" -c 'import platform, ssl, sys; assert sys.version_info[:3] == (3,11,18) and platform.machine() == "arm64"; print(ssl.OPENSSL_VERSION)'
echo "UV_PYTHON=$prefix/bin/python3.11" >> "$GITHUB_ENV"
echo 'UV_PYTHON_DOWNLOADS=never' >> "$GITHUB_ENV"
