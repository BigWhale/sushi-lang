("(" @open ")" @close)
("[" @open "]" @close)
(interpolation "{" @open "}" @close)
(("\"" @open "\"" @close) (#set! rainbow.exclude))
