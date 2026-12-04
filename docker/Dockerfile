# VeriFiscale development image: official Odoo 19 Community + project extras.
FROM odoo:19.0

USER root
COPY docker/requirements.txt /tmp/verifiscale-requirements.txt
# Debian-installed dependencies (idna, typing_extensions...) cannot be upgraded
# in place by pip: install the newer copies alongside, under /usr/local.
RUN pip3 install --no-cache-dir --break-system-packages --ignore-installed \
        -r /tmp/verifiscale-requirements.txt \
    && rm /tmp/verifiscale-requirements.txt

# Third-party UI add-on (not part of VeriFiscale): OCA web_responsive gives
# Community the full-screen app home page. Pinned to a reviewed commit of
# OCA/web 19.0 (2026-11-11); bump OCA_WEB_REF deliberately.
ARG OCA_WEB_REF=caa680839df358c28b40750c656ee7d9a7c06003
RUN mkdir -p /mnt/oca-addons \
    && curl -fsSL "https://github.com/OCA/web/archive/${OCA_WEB_REF}.tar.gz" -o /tmp/oca-web.tgz \
    && tar -xzf /tmp/oca-web.tgz -C /tmp \
    && cp -r "/tmp/web-${OCA_WEB_REF}/web_responsive" /mnt/oca-addons/ \
    && rm -rf /tmp/oca-web.tgz "/tmp/web-${OCA_WEB_REF}" \
    && chown -R odoo:odoo /mnt/oca-addons
USER odoo
