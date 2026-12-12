"""Explicit scope reference for the four Phase1 two-access programs (v1).

This is a scope selection reference, not a replacement for herd's Arm model.
The only outcome removed by ordering in these exact binary-valued programs is
the focus cycle. Every ordered edge of that cycle must cover its communicating
PEs. In split-ISH the communication cycle crosses a node boundary unless all
roles and relevant location endpoints belong to the same node; socket boundaries
within a node do not split ISH. Callers with exact location placement pass it;
omitting it is only a reference query for an otherwise in-domain program.
Stock herd does not take our node/shareability map as an input.
"""


def full_cycle_covered(variant, domain, role_nodes, location_nodes=None):
    if domain not in ('split-ISH', 'wide-ISH'):
        raise ValueError('unknown shareability mapping')
    if not role_nodes:
        raise ValueError('scope requires the explicit role map')
    if location_nodes is not None and not location_nodes:
        raise ValueError('scope requires nonempty explicit location placement')
    endpoints = tuple(role_nodes) + (() if location_nodes is None else tuple(location_nodes))
    if variant == 'relaxed':
        return False
    if variant == 'ar':
        return True  # LDAR RCsc / STLR on coherent Normal memory, not LDAPR.
    if variant not in ('dmb-ish', 'dmb-osh', 'dmb-sy',
                       'dsb-ish', 'dsb-osh', 'dsb-sy'):
        raise ValueError('unknown instruction variant')
    return (not variant.endswith('-ish') or domain == 'wide-ISH' or
            len(set(endpoints)) == 1)
