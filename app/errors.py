"""Erreurs métier, chacune associée à un code HTTP et un code stable.

L'API sérialise ces erreurs sous la forme ``{"erreur": ..., "code": ...}``.
Les codes stables (``conflit``, ``introuvable``…) permettent au frontend de
réagir sans analyser le message en français, qui reste destiné à l'humain.
"""


class DomainError(Exception):
    """Erreur métier générique."""

    status = 400
    code = "erreur"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class ValidationError(DomainError):
    status = 400
    code = "validation"


class AuthError(DomainError):
    status = 401
    code = "non_authentifie"


class ForbiddenError(DomainError):
    status = 403
    code = "interdit"


class NotFoundError(DomainError):
    status = 404
    code = "introuvable"


class ConflictError(DomainError):
    status = 409
    code = "conflit"
