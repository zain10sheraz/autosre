# k3d deployment (ShopLite)

Not run on the 8 GB dev laptop (Docker + the agents already fill it); the chart is linted and
rendered in CI (`helm lint`, `helm template`). To try it on a machine with ~4 GB spare:

```bash
k3d cluster create autosre --agents 0
helm install shoplite deploy/helm/shoplite --set image.tag=latest
kubectl get pods
```

Images come from `ghcr.io/<owner>/shoplite-*`, pushed by `.github/workflows/images.yml` on merge
to main (make the packages public in GitHub to pull without a secret).
