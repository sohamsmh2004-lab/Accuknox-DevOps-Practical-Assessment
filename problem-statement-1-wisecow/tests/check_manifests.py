#!/usr/bin/env python3
"""Static consistency checks for the Kubernetes manifests (needs PyYAML).

    pip install pyyaml
    python problem-statement-1-wisecow/tests/check_manifests.py

Checks that Deployment labels/selectors, Service selector/ports, Ingress
backend, TLS secret names, issuers, namespaces and image names all agree.
Prints one line per check; exit code 1 if any check fails.
"""
import glob
import os
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
K8S = os.path.join(HERE, "..", "k8s")
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))


def load():
    docs = {}
    for path in sorted(glob.glob(os.path.join(K8S, "**", "*.yaml"), recursive=True)):
        if os.path.basename(path) == "kustomization.yaml":
            continue
        with open(path) as f:
            for doc in yaml.safe_load_all(f):
                if doc:
                    docs[(doc["kind"], doc["metadata"].get("namespace"), doc["metadata"]["name"])] = (path, doc)
    return docs


def main():
    docs = load()
    get = lambda kind, ns, name: docs.get((kind, ns, name), (None, None))[1]   # noqa: E731
    dep, svc, ing = get("Deployment", "wisecow", "wisecow"), get("Service", "wisecow", "wisecow"), get("Ingress", "wisecow", "wisecow")
    check("Deployment, Service, Ingress, Namespace all exist",
          all([dep, svc, ing, get("Namespace", None, "wisecow")]))
    if not all([dep, svc, ing]):
        return 1

    # kustomization lists every YAML file in k8s/
    with open(os.path.join(K8S, "kustomization.yaml")) as f:
        listed = set(yaml.safe_load(f)["resources"])
    on_disk = {os.path.relpath(p, K8S).replace(os.sep, "/") for p in glob.glob(os.path.join(K8S, "**", "*.yaml"), recursive=True)} - {"kustomization.yaml"}
    check("kustomization.yaml lists every manifest file", listed == on_disk, f"{sorted(listed ^ on_disk)}")

    tmpl = dep["spec"]["template"]
    c = tmpl["spec"]["containers"][0]
    port_names = {p["name"]: p["containerPort"] for p in c["ports"]}
    check("Deployment selector matches pod template labels",
          all(tmpl["metadata"]["labels"].get(k) == v for k, v in dep["spec"]["selector"]["matchLabels"].items()))
    check("Service selector matches pod template labels",
          all(tmpl["metadata"]["labels"].get(k) == v for k, v in svc["spec"]["selector"].items()))
    check("Service targetPort refers to a named container port", svc["spec"]["ports"][0]["targetPort"] in port_names)
    check("Container port is 4499 (Wisecow SRVPORT)", port_names.get("http") == 4499)
    check("Probes use the named container port",
          c["readinessProbe"]["httpGet"]["port"] in port_names and c["livenessProbe"]["httpGet"]["port"] in port_names)
    check("Resource requests and limits are set",
          all(k in c["resources"] for k in ("requests", "limits")) and
          all(r in c["resources"]["limits"] for r in ("cpu", "memory")))
    check("Container runs as non-root with read-only root fs",
          tmpl["spec"]["securityContext"]["runAsNonRoot"] is True and c["securityContext"]["readOnlyRootFilesystem"] is True
          and c["securityContext"]["allowPrivilegeEscalation"] is False)
    check("Default image is the locally built wisecow:local (no pull secret needed)", c["image"] == "wisecow:local")
    check("No imagePullSecrets (image must be pullable anonymously)", "imagePullSecrets" not in tmpl["spec"])

    backend = ing["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]
    svc_ports = {p["name"]: p["port"] for p in svc["spec"]["ports"]}
    check("Ingress backend service name = Service name", backend["name"] == svc["metadata"]["name"])
    check("Ingress backend port exists on the Service",
          backend["port"].get("name") in svc_ports or backend["port"].get("number") in svc_ports.values())
    check("Ingress class is nginx", ing["spec"]["ingressClassName"] == "nginx")

    host = ing["spec"]["rules"][0]["host"]
    tls = ing["spec"]["tls"][0]
    check("Ingress TLS hosts include the rule host", host in tls["hosts"])
    cert = get("Certificate", "wisecow", "wisecow-tls")
    check("Certificate exists and its secretName = Ingress TLS secretName",
          bool(cert) and cert["spec"]["secretName"] == tls["secretName"])
    check("Certificate dnsNames include the Ingress host", bool(cert) and host in cert["spec"]["dnsNames"])
    issuer_ref = cert["spec"]["issuerRef"] if cert else {}
    ca_issuer = get("ClusterIssuer", None, issuer_ref.get("name"))
    check("Certificate issuerRef points to an existing ClusterIssuer",
          issuer_ref.get("kind") == "ClusterIssuer" and bool(ca_issuer))
    ca_cert = get("Certificate", "cert-manager", "wisecow-local-ca")
    check("CA issuer secret = CA certificate secret",
          bool(ca_issuer and ca_cert) and ca_issuer["spec"]["ca"]["secretName"] == ca_cert["spec"]["secretName"])
    check("CA certificate is isCA and lives in cert-manager's namespace",
          bool(ca_cert) and ca_cert["spec"]["isCA"] is True)
    boot = get("ClusterIssuer", None, ca_cert["spec"]["issuerRef"]["name"]) if ca_cert else None
    check("CA certificate is signed by the self-signed bootstrap issuer", bool(boot) and "selfSigned" in boot["spec"])
    ns = {k[1] for k in docs if k[0] in ("Deployment", "Service", "Ingress")}
    check("Deployment, Service and Ingress share one namespace", ns == {"wisecow"})
    print(f"\n{sum(results)}/{len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
