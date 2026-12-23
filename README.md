# Portal Reader

Ebooks and comics kept on this server: browse, read, details and covers of series, send to an e-reader, convert. Goes to `modules/reader/` of the Portal Server.

- `reader.py` - the module: roots, index, shelves, readers, notes, routes
- `series.py` - which comics belong together (chapter and volume folders are never a series), reading order
- `about.py` - details of series from outside sources; every source is off until an admin switches it on

Data: `data/reader/`. What is noted about a series (tags, notes, details) is kept beside it in `.portal-books.json`, or under `data/reader/meta/` for a read-only root.
