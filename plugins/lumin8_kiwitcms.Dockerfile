# Kiwi TCMS + lumin8 overlays from plugins/ (lumin8_storage: Azure Blob Storage
# for uploads). Build from the repository root:
#
#   docker build -f plugins/lumin8_kiwitcms.Dockerfile -t tcms .
#
# Only installs the overlays on top of the stock image; nothing upstream is changed.
# With no KIWI_AZURE_STORAGE_* variables set the image behaves exactly like stock.
ARG KIWI_IMAGE=pub.kiwitcms.eu/kiwitcms/kiwitcms:latest
FROM ${KIWI_IMAGE}

# The stock image already owns /venv as uid 1001 and runs as it, so install as
# that user: no root step and no `chown -R /venv`, which would copy the whole venv
# into a new layer. --chown lets pip write its build files next to the sources.
USER 1001

COPY --chown=1001 plugins/ /tmp/lumin8/plugins/

# Installs every lumin8_* package and its pinned dependencies (tests excluded,
# see plugins/pyproject.toml), then copies the settings glue from
# plugins/tcms_settings_dir/ into the stock tcms_settings_dir package.
# Resolve site-packages at build time (lib vs lib64) instead of hard-coding it.
RUN /venv/bin/pip install --no-cache-dir /tmp/lumin8/plugins && \
    SITE=$(/venv/bin/python -c "import sysconfig; print(sysconfig.get_paths()['purelib'])") && \
    cp /tmp/lumin8/plugins/tcms_settings_dir/lumin8_*.py "$SITE/tcms_settings_dir/" && \
    rm -rf /tmp/lumin8
