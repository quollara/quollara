r"""Regular expressions for common formats, for use with ``Matches``.

Every pattern is in the portable regex subset and uses ASCII digits
(``[0-9]``), because ``\d`` matches any Unicode digit.

Example::

    qa.rules.Matches("Licence Address Line 3", qa.patterns.CA_POSTAL_CODE)
"""

NANP_PHONE = (
    r"^(\+?1[ .-]?)?(\([2-9][0-9]{2}\)|[2-9][0-9]{2})[ .-]?[2-9][0-9]{2}[ .-]?[0-9]{4}$"
)
"""A North American (NANP) phone number.

Accepts 10 digits with or without separators, an optional ``+1`` or ``1``
prefix, and an area code in parentheses: ``4166650062``, ``416-665-0062``,
``(416) 665-0062``, ``+1 416 665 0062``. The area code and exchange cannot
start with 0 or 1.
"""

CA_POSTAL_CODE = (
    r"^[ABCEGHJ-NPRSTVXY][0-9][ABCEGHJ-NPRSTV-Z] ?[0-9][ABCEGHJ-NPRSTV-Z][0-9]$"
)
"""A complete Canadian postal code in upper case, with or without a space.

Accepts ``M5A 3K8`` and ``M5A3K8``. Rejects partial codes such as ``L0C``,
letters that are never used (D, F, I, O, Q, U, and W or Z first), and lower
case; prefix the pattern with ``(?i)`` to allow lower case.
"""
