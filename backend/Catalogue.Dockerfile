FROM dhi.io/python@sha256:e8b15da44d5789e5279111aff9425be1e33c560caebc1251cb95675ccc692683 AS zones
FROM docker.io/library/python@sha256:126f2210ebec7ff8255c04c07ffe01d28b3bbce1bad53db9eb07291d26515b42 AS build
WORKDIR /build
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
COPY runtime-musl.lock ./
RUN python -m pip download --only-binary=:all: --no-deps --require-hashes --index-url https://pypi.org/simple -r runtime-musl.lock -d /wheels
RUN --network=none python -m pip install --ignore-installed --target /deps --no-index --find-links=/wheels --only-binary=:all: --no-compile --require-hashes -r runtime-musl.lock
FROM dhi.io/python@sha256:f619b33027635327af5d8f764f573a41bc6bcbb3e6f2e48a8ee2d62f203786e1
USER 0
RUN --network=none --mount=type=bind,from=zones,source=/usr/share/zoneinfo,target=/fallback-zones,ro ["python", "-I", "-B", "-c", "\nfrom pathlib import Path\nimport shutil,sysconfig,sys,re\nfrom zoneinfo import ZoneInfo, ZoneInfoNotFoundError\ntry:\n    ZoneInfo('Asia/Kolkata')\nexcept ZoneInfoNotFoundError:\n    z=Path('/usr/share/zoneinfo/Asia/Kolkata')\n    z.parent.mkdir(parents=True,exist_ok=True)\n    shutil.copyfile('/fallback-zones/Asia/Kolkata',z)\n    ZoneInfo('Asia/Kolkata')\ndef remove(p):\n    if p.is_symlink() or p.is_file(): p.unlink()\n    elif p.is_dir(): shutil.rmtree(p)\nfor root in map(Path,sys.path):\n    if root.name in ('dist-packages','site-packages') and root.is_dir():\n        for p in root.iterdir():\n            if p.name in ('pip','setuptools','wheel','pkg_resources','_distutils_hack','distutils-precedence.pth') or re.fullmatch(r'(pip|setuptools|wheel)-[0-9].*[.](dist|egg)-info',p.name):\n                remove(p)\nremove(Path(sysconfig.get_path('stdlib'))/'ensurepip')\nfor root in ('/usr/bin','/usr/local/bin'):\n    for name in ('pip','pip3','pip3.15','wheel','easy_install','easy_install-3.15'):\n        remove(Path(root)/name)\n"]
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONNOUSERSITE=1 PYTHONPATH=/opt/deps:/app
COPY --from=build /deps/ /opt/deps/
WORKDIR /app
COPY catalogue/ /app/backend/catalogue/
USER 10001:10001
ENTRYPOINT ["python","-B","-m","uvicorn"]
CMD ["backend.catalogue.api:app","--host","0.0.0.0","--port","8000","--no-access-log"]
