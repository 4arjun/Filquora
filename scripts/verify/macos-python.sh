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
 ssl_prefix="$(brew --prefix openssl@3)"
 # Apple's linker accepts -rpath and Homebrew dylibs have absolute install names.
 # CPython 3.11's automatic OpenSSL rpath probe can select GNU linker flags.
 export CPPFLAGS="-I$ssl_prefix/include"
 export LDFLAGS="-L$ssl_prefix/lib -Wl,-rpath,$ssl_prefix/lib"
 export PKG_CONFIG_PATH="$ssl_prefix/lib/pkgconfig"
 ./configure --prefix="$prefix" --with-openssl="$ssl_prefix" --with-openssl-rpath=no --with-ensurepip=install
 if ! grep -q '^MODULE__SSL_STATE=yes' Makefile; then
   grep -A45 'whether OpenSSL provides required ssl module APIs' config.log | head -50
   exit 1
 fi
 make -j"$(sysctl -n hw.ncpu)"
 make install
fi
"$prefix/bin/python3.11" -c 'import platform, ssl, sys; assert sys.version_info[:3] == (3,11,18) and platform.machine() == "arm64"; print(ssl.OPENSSL_VERSION)'
echo "UV_PYTHON=$prefix/bin/python3.11" >> "$GITHUB_ENV"
echo 'UV_PYTHON_DOWNLOADS=never' >> "$GITHUB_ENV"
