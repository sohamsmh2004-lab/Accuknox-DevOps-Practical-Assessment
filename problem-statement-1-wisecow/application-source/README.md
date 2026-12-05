# Wisecow application source

`wisecow.sh` is the **unmodified** original script from
https://github.com/nyrahul/wisecow (Apache-2.0, see `LICENSE`).

What it does: a tiny Bash "web server". It listens on TCP port **4499** with
`nc` (netcat), and for every request runs `fortune` to get a quote and
`cowsay` to draw a cow saying it, returned inside `<pre>` tags.

Runtime dependencies: `bash`, `fortune` (fortune-mod + fortunes-min),
`cowsay`, `nc` (netcat-openbsd, needs the `-N` flag).

Limitation worth knowing: it serves ONE connection at a time and has no TLS.
That is why TLS is terminated at the Kubernetes Ingress (see ../README.md).
