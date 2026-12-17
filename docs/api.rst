API reference
=============

Every name below is also importable from :mod:`pyecb` itself
(``from pyecb import EcbClient``).

Client (``pyecb.client``)
-------------------------

.. autoclass:: pyecb.client.EcbClient
   :members:
   :undoc-members:
   :show-inheritance:
   :exclude-members: distribution, project_url, default_base_url,
      default_timeout, rate_limit, throttle_key, retry_policy, logger,
      response_encoding, force_user_agent

Keys and periods (``pyecb.keys``, ``pyecb.periods``)
----------------------------------------------------

.. autofunction:: pyecb.keys.build_key

.. autofunction:: pyecb.periods.parse_period

.. data:: pyecb.keys.KeySpec

   What a ``key`` argument accepts: a key string such as ``D.USD+JPY.EUR.SP00.A``
   (an empty part is a wildcard, ``+`` joins alternatives), a mapping of
   dimension ids to a code, a ``+``-joined string, a list of codes or ``None``
   (wildcard), or ``None`` for every series of the dataflow.

Constants
---------

.. data:: pyecb.client.BASE_URL

   Root of the ECB Data Portal web service,
   ``https://data-api.ecb.europa.eu/service``.

.. data:: pyecb.client.RATE_LIMIT

   The request limit every client keeps to: one request per second. The ECB
   publishes no limit, so this is the client's own choice. A client built
   with a faster ``requests_per_second`` raises ``pyecb.RateLimitError``.

Helper modules
--------------

These modules hold the client's pure helpers (no HTTP); their functions are
private.

.. automodule:: pyecb.structure

.. automodule:: pyecb.frames

.. automodule:: pyecb.incremental

Command line (``pyecb.cli``)
----------------------------

.. autofunction:: pyecb.cli.cli

.. autofunction:: pyecb.cli.main
