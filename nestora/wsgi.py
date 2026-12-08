"""
WSGI config for nestora project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application
import socketio

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'nestora.settings')

django_application = get_wsgi_application()

# Wrap Django WSGI app with Socket.IO server middleware
from housing.sockets import sio
application = socketio.WSGIApp(sio, django_application)
