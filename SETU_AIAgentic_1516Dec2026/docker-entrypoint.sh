#!/bin/sh
# Chapter 9, Topic 88: the image's entry point. /app/work may be an empty
# tmpfs or volume, so make the folders the reviewer writes to first.
set -eu
mkdir -p /app/work/home /app/work/tmp

case "${1:-worker}" in
  worker) shift || true; exec python -m reviewer.temporal.worker "$@" ;;
  review) shift; exec python -m reviewer.review "$@" ;;
  start)  shift; exec python -m reviewer.temporal.start "$@" ;;
  ci)     shift; exec python -m reviewer.ci.run "$@" ;;
  ingest) shift; [ $# -gt 0 ] || set -- kb/sources; exec python -m reviewer.kb.ingest "$@" ;;
  *)      exec "$@" ;;
esac
