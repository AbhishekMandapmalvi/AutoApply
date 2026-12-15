"""Local title compatibility independent of missing requirements."""

import re

from core.geo_names import fold

_FAMILIES = (
    {"estoquista", "auxiliar de estoque", "assistente de estoque", "stock clerk", "inventory assistant"},
    {"operador de caixa", "caixa", "cashier"},
    {"repositor", "repositor de mercadorias", "shelf stocker"},
    {"vendedor", "vendedora", "consultor de vendas", "consultora de vendas", "sales associate"},
    {"atendente de loja", "balconista", "retail assistant", "store assistant"},
    {"auxiliar administrativo", "assistente administrativo", "administrative assistant"},
    {"auxiliar de logistica", "assistente de logistica", "logistics assistant"},
    {"desenvolvedor de software", "programador", "software developer", "software engineer"},
    {"tecnico de enfermagem", "tecnica de enfermagem", "nursing technician"},
)
_FAMILY = {term: family for family in _FAMILIES for term in family}
_EXTRAS = {"de", "da", "do", "em", "jr", "junior", "pleno", "sr", "senior", "i", "ii", "iii"}


def _name(value):
    return " ".join(word for word in re.findall(r"\w+", fold(value)) if word not in _EXTRAS)


_KEYED_FAMILY = {_name(term): family for term, family in _FAMILY.items()}


def equivalent_titles(titles):
    return sorted({variant for title in titles for variant in _KEYED_FAMILY.get(_name(title), ())
                   if variant != fold(title)})


def title_compatibility(title, targets):
    if not title or not targets:
        return None
    left = _name(title)
    left_words = set(left.split())
    best = 0
    for target in targets:
        right = _name(target)
        if not right or not left:
            continue
        if left == right or (
            left in _KEYED_FAMILY and _KEYED_FAMILY[left] == _KEYED_FAMILY.get(right)
        ):
            return 100
        right_words = set(right.split())
        similarity = round(80 * len(left_words & right_words) / len(left_words | right_words))
        best = max(best, similarity)
    return best
