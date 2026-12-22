# Writes the digest of the ost_dock sources, so that a test can tell a stale
# binary from a current one: cmake -DOUT=<header> -DFILES=<a|b|c> -P this file.
string(REPLACE "|" ";" FILES "${FILES}")
set(HASHES "")
foreach(FILE IN LISTS FILES)
    file(SHA256 "${FILE}" HASH)
    string(APPEND HASHES "${HASH}")
endforeach()
string(SHA256 DIGEST "${HASHES}")
file(WRITE "${OUT}" "#define OST_DOCK_SOURCE_DIGEST \"${DIGEST}\"\n")
