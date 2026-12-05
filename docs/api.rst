API reference
=============

Client
------

.. autoclass:: pyecb.EcbClient
   :members:
   :undoc-members:
   :show-inheritance:

Keys and periods
----------------

.. autofunction:: pyecb.build_key

.. autofunction:: pyecb.parse_period

.. data:: pyecb.KeySpec

   What a ``key`` argument accepts: a key string such as ``D.USD+JPY.EUR.SP00.A``
   (an empty part is a wildcard, ``+`` joins alternatives), a mapping of
   dimension ids to a code, a ``+``-joined string, a list of codes or ``None``
   (wildcard), or ``None`` for every series of the dataflow.

Cache
-----

.. data:: pyecb.DEFAULT_CACHE_DIR

   Default ``cache_dir``: cache in ``~/.cache/pyecb``.

   The home directory is resolved when the client is constructed, not at import.
   Pass ``cache_dir=None`` (or ``""``) instead to turn the on-disk cache off.
   The sentinel comes from `wrapkit <https://github.com/hmorao95/wrapkit>`_.

Constants
---------

.. data:: pyecb.BASE_URL

   Root of the ECB Data Portal web service,
   ``https://data-api.ecb.europa.eu/service``.

.. data:: pyecb.RATE_LIMIT

   The request limit every client keeps to: one request per second. The ECB
   publishes no limit, so this is the client's own choice. A client built
   with a faster ``requests_per_second`` raises ``pyecb.RateLimitError``.

Command line
------------

.. autofunction:: pyecb.main
