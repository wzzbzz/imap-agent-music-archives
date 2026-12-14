#!/bin/sh
# Writes the character network (characters, songs, themes, who appears with whom) to character_graph.json.
cd "$(dirname "$0")"
out=${1:-character_graph.json}
docker compose exec -T db psql -U archive song_archive -tA -f - < ui/character_graph.sql > "$out" && \
python3 -c "import json,sys;d=json.load(open(sys.argv[1]));print(f\"{sys.argv[1]}: {len(d['characters'])} characters, {len(d['songs'])} songs, {len(d['themes'])} themes, {len(d['links'])} links\")" "$out"
