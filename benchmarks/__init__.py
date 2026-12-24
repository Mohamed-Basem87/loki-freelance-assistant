"""Reproducible synthetic benchmark harness for the Loki ingestion pipeline.

Everything under this package uses disposable temporary directories, synthetic
``*.invalid`` URLs and inert local files. It never touches production data,
never makes network calls and never sends notifications.
"""
