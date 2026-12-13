# k3d deployment (ShopLite)

**Verified on a real cluster on 13 Dec 2026** (k3d v5.9.0, k3s v1.35, Helm 3.16, on an 8 GB laptop):
all five pods (orders, payments, inventory, Postgres with pgvector, Redis) reached Ready, and six orders
went through orders -> inventory -> payments -> Postgres and came back `confirmed`. Pods used about
80 MB each. The chart deploys **ShopLite only**; the AutoSRE API and console run from Docker Compose
(`make up-web`) and are not part of the chart.

```bash
k3d cluster create autosre --agents 0 --no-lb --wait
# images: pulled from GHCR (public packages) or built locally and imported:
for s in orders payments inventory; do
  docker build -t local/shoplite-$s:dev --build-arg SERVICE=$s victim-app
done
k3d image import local/shoplite-{orders,payments,inventory}:dev -c autosre
helm install shoplite deploy/helm/shoplite \
  --set image.registry=local --set image.tag=dev --set image.pullPolicy=Never
kubectl get pods
kubectl port-forward svc/orders 18000:8000   # then POST /orders on localhost:18000
```

Notes from the real run:

- **Memory:** Kubernetes next to Docker Desktop on 8 GB crashed WSL twice (`0x8007274c`). Stop the Compose
  stack first (`docker compose stop`) and delete the cluster when done: `k3d cluster delete autosre`.
- **Slow first start:** the first `pgvector` pull takes minutes. The chart has a startup probe (5 min) so
  the services wait for Postgres instead of being restarted by the liveness probe. Before that probe
  existed, orders, payments and inventory restarted 5 times each.
- **Not covered:** Prometheus/Loki/Grafana and the chaos engine are not deployed in the cluster, and the
  GHCR images were not pulled in this test (local images were imported), so the registry path is untested.
