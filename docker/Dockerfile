# VeriFiscale development image: official Odoo 19 Community + project extras.
FROM odoo:19.0

USER root
COPY docker/requirements.txt /tmp/verifiscale-requirements.txt
RUN pip3 install --no-cache-dir --break-system-packages -r /tmp/verifiscale-requirements.txt \
    && rm /tmp/verifiscale-requirements.txt
USER odoo
