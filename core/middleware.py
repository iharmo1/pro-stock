"""
App Core - Middlewares personnalisés
Journal d'activité, alertes de stock
"""

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.conf import settings
from .models import JournalActivite


class ActivityLogMiddleware:
    """
    Middleware de journalisation automatique des requêtes.
    Enregistre les actions POST significatives dans le journal.
    """

    EXCLUDED_PATHS = [
        '/static/', '/media/', '/favicon.ico',
        '/api/', '__debug__', '/admin/jsi18n/',
    ]

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        """Traitement avant la vue."""
        return None


class StockAlertMiddleware:
    """
    Middleware qui vérifie les alertes de stock critiques.
    Stocke le nombre d'alertes dans request pour usage dans les templates.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            # Le comptage est fait dans le context processor pour la performance
            pass
        response = self.get_response(request)
        return response


class LectureSeuleMiddleware:
    """
    Applique le rôle CONSULTANT (lecture seule) à tous les modules :
    seules la déconnexion et la gestion de son propre profil restent possibles.
    """

    METHODES_LECTURE = ('GET', 'HEAD', 'OPTIONS')
    VUES_AUTORISEES = ('core:login', 'core:connexion', 'core:logout', 'core:deconnexion', 'core:profil')

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = request.user
        if (
            request.method in self.METHODES_LECTURE
            or not user.is_authenticated
            or user.is_superuser
            or user.role != user.Role.CONSULTANT
            or request.resolver_match.view_name in self.VUES_AUTORISEES
        ):
            return None

        message = "Votre compte est en lecture seule."
        if '/api/' in request.path:
            return JsonResponse({"success": False, "error": message}, status=403)
        messages.error(request, message)
        return redirect('dashboard:index')
