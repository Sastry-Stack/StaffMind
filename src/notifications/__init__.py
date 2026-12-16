"""Outbound notification transport.

Application code imports ONLY `src.notifications.email` (the port). Provider
SDKs live behind `src.notifications.providers.*` and are imported nowhere else
— see tests/test_email_architecture.py, which fails the build otherwise.
"""
