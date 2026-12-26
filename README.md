# AWS Task Board: production-style practice project

Build and operate a small task-tracking application while practicing the AWS services commonly found in production environments. The API is a Python/Flask container, its task records live in DynamoDB, and a static HTML/JavaScript UI is served through CloudFront.

> **Practice account only:** this stack creates billable services, including an EKS control plane, EC2 workers, a NAT Gateway, load balancers, CloudFront, WAF, GuardDuty, CloudTrail, EFS, and a KMS key. Set an AWS budget alert first, use a disposable account, and follow the teardown section as soon as you finish. Costs vary by region and usage; EKS, NAT Gateway, WAF, CloudTrail, and EFS can incur charges even when idle.

## 1. Architecture and request flow

```text
Browser
  | HTTPS
  v
Route 53 (optional custom hostname) --> CloudFront + CloudFront-scope WAF
                                          | /       private S3 UI bucket (OAC)
                                          | /api/*  ALB origin (HTTP practice origin)
                                          v
                                    Regional WAF --> ALB (AWS Load Balancer Controller)
                                                       |
                                                       v
                                         EKS pods in private subnets
                                         | IRSA             | stdout
                                         v                  v
                                      DynamoDB          CloudWatch*

EKS managed node group -> EC2 instances in a managed Auto Scaling Group
                         <- Cluster Autoscaler responds to pod demand
EBS CSI -> encrypted gp3 EBS volumes (single-node attachment)
EFS CSI -> encrypted shared EFS filesystem (ReadWriteMany)

EventBridge schedule -> Lambda -> DynamoDB count + Secrets Manager HMAC key
CodePipeline (S3 source ZIP) -> CodeBuild/tests/Docker build -> ECR
CloudTrail -> private S3 audit bucket; GuardDuty analyzes account activity
SSM Parameter Store -> non-secret application configuration
KMS -> encryption for DynamoDB, ECR, EFS, Secrets Manager, and pipeline artifacts
```

`*` EKS control-plane, Lambda, CodeBuild, WAF, and CloudTrail activity has AWS-native logging/metrics. The API writes structured errors and request logs to container stdout; view those with `kubectl logs`.

The CloudFront API origin is optional during the initial Terraform apply: the ALB hostname does not exist until the Kubernetes Ingress creates it. The guide applies Terraform once to create the platform, installs the ALB controller and app, then applies Terraform again with the ALB hostname to enable the HTTPS CloudFront `/api/*` route. CloudFront talks HTTP to the ALB in this practice setup; for a real production system, configure TLS from CloudFront to an HTTPS ALB origin.

## 2. AWS service map

| Service | How this project uses it |
| --- | --- |
| EC2 / Auto Scaling Groups | EKS managed worker nodes are EC2 instances in an EKS-managed ASG. Cluster Autoscaler changes the ASG desired capacity between 1 and 4 nodes. |
| EKS | Runs the API Deployment, Service, Ingress, and HPA across private subnets. |
| Lambda | Scheduled daily task-count report, with an HMAC signature. |
| VPC | Two public and two private subnets over two Availability Zones; workers are private. One NAT Gateway is used to limit practice cost. |
| ELB | AWS Load Balancer Controller creates an internet-facing ALB for the Ingress. An optional manifest creates an NLB for comparison. |
| Route 53 | Optional DNS validation and alias record for a hostname in a hosted zone you already own. |
| CloudFront | HTTPS UI delivery and optional `/api/*` proxy; S3 is private behind Origin Access Control (OAC). |
| S3 | Private UI, CodePipeline source/artifacts, and CloudTrail audit-log buckets. |
| EBS / EFS | EBS CSI-backed encrypted `gp3` PVC and EFS CSI-backed shared `ReadWriteMany` PVC are included as storage exercises. |
| IAM | Separate least-purpose roles for EKS, nodes, API/DynamoDB (IRSA), controllers, Lambda, CodeBuild, and CodePipeline. |
| Secrets Manager / SSM | Lambda creates and uses a signing key in Secrets Manager; the table name is stored in Parameter Store. |
| KMS | Customer-managed key for DynamoDB, ECR, EFS, Secrets Manager, and CodePipeline artifacts. |
| WAF / GuardDuty | Managed common-rule and rate-limit ACLs for CloudFront and ALB; GuardDuty detector enabled. |
| CloudWatch / CloudTrail | EKS control-plane, Lambda and CodeBuild logs; WAF metrics; account audit events delivered to S3. |
| ECR | Private container repository with scan-on-push. |
| CodePipeline / CodeBuild | Upload a source ZIP to S3 to run tests and build/push a tagged image to ECR. EKS rollout remains a deliberate manual approval step. |

## 3. Prerequisites

Use **PowerShell** from the project root (`AWS_Devops_Production_Level_Project`). Install and verify:

- An AWS account intended for learning, with a budget alert and permissions to create the resources/IAM roles in `infra/terraform`.
- AWS CLI v2, Terraform 1.6+, Docker Desktop using Linux containers, `kubectl`, and Helm 3.
- Python 3.11+ and `pip` for local tests (the container and Lambda use Python 3.12).
- AWS credentials configured for the practice account. Do not use root credentials or commit credentials/state files.

```powershell
aws --version
terraform version
docker version
kubectl version --client
helm version
python --version
aws sts get-caller-identity
```

If a command is not found, install that tool before continuing. Check that the selected AWS region supports EKS 1.35 and that your account has sufficient EKS/VPC/EC2 quotas.

## 4. Run locally first

The local stack uses Docker Compose and DynamoDB Local; it does not create AWS resources.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r .\app\requirements.txt pytest
python -m pytest .\app\tests -q
docker compose up --build
```

In another PowerShell window:

```powershell
Invoke-RestMethod http://localhost:8080/healthz
Invoke-RestMethod -Method Post -Uri http://localhost:8080/api/tasks `
  -ContentType "application/json" -Body '{"title":"Practice DynamoDB"}'
Invoke-RestMethod http://localhost:8080/api/tasks
```

Open `http://localhost:8080/api/tasks` to inspect the local JSON API. The static UI is served separately in AWS in the deployment steps below. Stop local containers with `Ctrl+C`, then:

```powershell
docker compose down
```

## 5. Configure and create the AWS foundation

From the project root, restrict the EKS Kubernetes API endpoint to your current public IPv4 address. If your network changes, update `admin_cidr` and re-apply Terraform.

```powershell
$Region = "us-east-1"
$MyIp = (Invoke-RestMethod -Uri "https://checkip.amazonaws.com").Trim()
$AdminCidr = "$MyIp/32"

@"
aws_region = "$Region"
admin_cidr = "$AdminCidr"
node_desired_size = 2
api_origin_domain = ""
app_domain = ""
route53_zone_id = ""
"@ | Set-Content -Encoding ascii .\infra\terraform\terraform.tfvars

terraform -chdir=infra/terraform init
terraform -chdir=infra/terraform fmt -check
terraform -chdir=infra/terraform validate
terraform -chdir=infra/terraform plan -out practice.tfplan
terraform -chdir=infra/terraform apply practice.tfplan
```

Read the plan before applying it. `admin_cidr` must be a single IPv4 CIDR such as `203.0.113.4/32`; do not use `0.0.0.0/0`. Terraform state is local in this exercise and contains infrastructure metadata. Keep it private and never commit it. A real team should use a secured remote state backend with locking and backups.

If you own a domain and already have its **public Route 53 hosted zone**, set `app_domain` to the hostname (for example `tasks.example.com`) and `route53_zone_id` to that zone ID before the first apply. Terraform requests and validates an ACM certificate in `us-east-1`, then creates the Route 53 alias to CloudFront. Otherwise leave both empty and use the CloudFront hostname.

Inspect outputs:

```powershell
terraform -chdir=infra/terraform output
$ClusterName = terraform -chdir=infra/terraform output -raw cluster_name
$VpcId = terraform -chdir=infra/terraform output -raw vpc_id
$TableName = terraform -chdir=infra/terraform output -raw tasks_table_name
$EcrUri = terraform -chdir=infra/terraform output -raw ecr_repository_url
$Region = terraform -chdir=infra/terraform output -raw aws_region
aws eks update-kubeconfig --region $Region --name $ClusterName
kubectl get nodes
```

Terraform creates two private worker subnets and one NAT Gateway shared by them. This saves on hourly NAT charges, but is **not** AZ-resilient. A production design normally uses a NAT Gateway per AZ, private service endpoints where appropriate, and a remote Terraform backend.

## 6. Install Kubernetes autoscaling and the ALB controller

Cluster Autoscaler watches pending pods and adjusts the managed node-group ASG; HPA scales the app pods. The Terraform-created IAM roles use EKS OIDC/IRSA rather than static AWS access keys.

```powershell
helm repo add metrics-server https://kubernetes-sigs.github.io/metrics-server/
helm repo update
helm upgrade --install metrics-server metrics-server/metrics-server `
  --namespace kube-system --create-namespace

$AutoscalerRole = terraform -chdir=infra/terraform output -raw cluster_autoscaler_role_arn
kubectl create serviceaccount cluster-autoscaler -n kube-system
kubectl annotate serviceaccount cluster-autoscaler -n kube-system `
  "eks.amazonaws.com/role-arn=$AutoscalerRole"
helm repo add autoscaler https://kubernetes.github.io/autoscaler
helm repo update
helm upgrade --install cluster-autoscaler autoscaler/cluster-autoscaler `
  --namespace kube-system `
  --set "autoDiscovery.clusterName=$ClusterName" `
  --set "awsRegion=$Region" `
  --set image.tag=v1.35.0 `
  --set rbac.serviceAccount.create=false `
  --set rbac.serviceAccount.name=cluster-autoscaler

$LbRole = terraform -chdir=infra/terraform output -raw load_balancer_controller_role_arn
kubectl create serviceaccount aws-load-balancer-controller -n kube-system
kubectl annotate serviceaccount aws-load-balancer-controller -n kube-system `
  "eks.amazonaws.com/role-arn=$LbRole"
helm repo add eks https://aws.github.io/eks-charts
helm repo update
helm upgrade --install aws-load-balancer-controller eks/aws-load-balancer-controller `
  --namespace kube-system `
  --set "clusterName=$ClusterName" `
  --set "region=$Region" `
  --set "vpcId=$VpcId" `
  --set serviceAccount.create=false `
  --set serviceAccount.name=aws-load-balancer-controller

kubectl get deployments -n kube-system
```

The controller chart and metrics-server are installed from their upstream Helm repositories. Review and pin chart versions for repeatable production deployments. If you later remove/recreate the cluster, these in-cluster Helm releases and service accounts must be installed again.

## 7. Build and deploy the Task Board API

For the first image, build and push from Docker Desktop. EKS worker nodes pull from ECR using their node role.

```powershell
$AccountId = aws sts get-caller-identity --query Account --output text
$EcrHost = "$AccountId.dkr.ecr.$Region.amazonaws.com"
aws ecr get-login-password --region $Region | docker login --username AWS --password-stdin $EcrHost
docker build -f .\app\Dockerfile -t "${EcrUri}:initial" .\app
docker push "${EcrUri}:initial"
docker tag "${EcrUri}:initial" "${EcrUri}:latest"
docker push "${EcrUri}:latest"
```

Create rendered manifests without editing the source YAML:

```powershell
$Generated = ".\deploy-generated"
New-Item -ItemType Directory -Force $Generated | Out-Null
$AppRole = terraform -chdir=infra/terraform output -raw app_irsa_role_arn
$WafArn = terraform -chdir=infra/terraform output -raw regional_waf_arn
$EfsId = terraform -chdir=infra/terraform output -raw efs_file_system_id

(Get-Content .\k8s\service-account.yaml -Raw).Replace("__APP_ROLE_ARN__", $AppRole) |
  Set-Content -Encoding ascii "$Generated\service-account.yaml"
(Get-Content .\k8s\deployment.yaml -Raw).Replace("__IMAGE_URI__", $EcrUri).Replace("__TABLE_NAME__", $TableName).Replace("__AWS_REGION__", $Region) |
  Set-Content -Encoding ascii "$Generated\deployment.yaml"
(Get-Content .\k8s\ingress.yaml -Raw).Replace("__REGIONAL_WAF_ARN__", $WafArn) |
  Set-Content -Encoding ascii "$Generated\ingress.yaml"
(Get-Content .\k8s\efs-storage.yaml -Raw).Replace("__EFS_ID__", $EfsId) |
  Set-Content -Encoding ascii "$Generated\efs-storage.yaml"

kubectl apply -f .\k8s\namespace.yaml
kubectl apply -f "$Generated\service-account.yaml"
kubectl apply -f "$Generated\deployment.yaml"
kubectl apply -f .\k8s\service.yaml
kubectl apply -f .\k8s\storageclass-gp3.yaml
kubectl apply -f .\k8s\hpa.yaml
kubectl apply -f "$Generated\ingress.yaml"
kubectl rollout status deployment/taskboard-api -n taskboard --timeout=10m
kubectl get pods,svc,ingress,hpa -n taskboard
```

The API gets DynamoDB permissions only from its IRSA role. `/healthz` is a liveness check; `/readyz` checks DynamoDB access. The API is intentionally a small **unauthenticated practice app**: do not put real or sensitive data in it or expose it as a production service without adding authentication, authorization, and an HTTPS ALB origin.

Wait for the Ingress to show an ALB hostname:

```powershell
kubectl get ingress taskboard -n taskboard --watch
```

Stop watching with `Ctrl+C` after `ADDRESS` is populated. Connect CloudFront to that ALB origin; this reconfigures the existing distribution and can take several minutes:

```powershell
$AlbHost = (kubectl get ingress taskboard -n taskboard -o jsonpath='{.status.loadBalancer.ingress[0].hostname}').Trim()
$TfvarsPath = ".\infra\terraform\terraform.tfvars"
$Tfvars = Get-Content $TfvarsPath -Raw
$Tfvars = $Tfvars -replace 'api_origin_domain = ""', "api_origin_domain = `"$AlbHost`""
Set-Content -Path $TfvarsPath -Value $Tfvars -Encoding ascii
terraform -chdir=infra/terraform apply
$DistributionId = terraform -chdir=infra/terraform output -raw cloudfront_distribution_id
aws cloudfront wait distribution-deployed --id $DistributionId
```

With a configured `app_domain`, the UI URL is that hostname; otherwise:

```powershell
$UiUrl = "https://$(terraform -chdir=infra/terraform output -raw cloudfront_domain)"
```

CloudFront serves the UI from S3 and forwards `/api/*` to the ALB. The UI calls the same hostname, so it does not need a separate API URL or browser CORS exception.

## 8. Publish the UI and verify end to end

Wait for the distribution update to finish before testing. Upload the static files and invalidate cached content:

```powershell
$WebBucket = terraform -chdir=infra/terraform output -raw frontend_bucket
$DistributionId = terraform -chdir=infra/terraform output -raw cloudfront_distribution_id
aws s3 sync .\app\static "s3://$WebBucket" --delete
aws cloudfront create-invalidation --distribution-id $DistributionId --paths "/*"
```

Open `$UiUrl` in a browser, create a task, and change its status. API checks:

```powershell
Invoke-RestMethod -Uri "$UiUrl/api/tasks"
Invoke-RestMethod -Method Post -Uri "$UiUrl/api/tasks" `
  -ContentType "application/json" -Body '{"title":"Verify the production-style flow"}'
kubectl logs -n taskboard deployment/taskboard-api --tail=50
aws dynamodb scan --table-name $TableName --region $Region
```

If an API call fails, check the pod readiness and ALB target health before changing infrastructure:

```powershell
kubectl describe pods -n taskboard
kubectl describe ingress taskboard -n taskboard
kubectl logs -n kube-system deployment/aws-load-balancer-controller --tail=100
```

## 9. Exercise the remaining services

### EBS (gp3) and EFS (shared)

These are deliberately standalone claims so the API does not depend on a volume. EBS is `ReadWriteOnce`; EFS is shared `ReadWriteMany`. EBS provisioning requires a pod consumer because the StorageClass waits for a node placement.

```powershell
kubectl apply -f .\k8s\ebs-claim.yaml
kubectl apply -f "$Generated\efs-storage.yaml"
kubectl apply -f .\k8s\storage-smoke.yaml
kubectl wait --for=condition=Ready pod/ebs-smoke pod/efs-smoke -n taskboard --timeout=10m
kubectl exec -n taskboard ebs-smoke -- cat /data/mounted.txt
kubectl exec -n taskboard efs-smoke -- cat /shared/mounted.txt
kubectl get pvc -n taskboard
```

To practice an NLB as an alternative to the Ingress ALB (creates a second billable public load balancer):

```powershell
kubectl apply -f .\k8s\nlb-service.yaml
kubectl get service taskboard-api-nlb -n taskboard --watch
```

Stop watching when `EXTERNAL-IP` is populated. Remove the NLB after the experiment:

```powershell
kubectl delete -f .\k8s\nlb-service.yaml
```

### Lambda, EventBridge, and Secrets Manager

The EventBridge rule invokes a Lambda once per day. It counts DynamoDB records and signs the report with a random key stored in Secrets Manager; the key itself is never logged.

```powershell
$LambdaName = terraform -chdir=infra/terraform output -raw daily_report_lambda_name
New-Item -ItemType Directory -Force .\deploy-generated | Out-Null
"{}" | Set-Content -Encoding ascii .\deploy-generated\lambda-input.json
aws lambda invoke --function-name $LambdaName --region $Region `
  --payload fileb://deploy-generated/lambda-input.json `
  .\deploy-generated\lambda-result.json
Get-Content .\deploy-generated\lambda-result.json
```

The first successful invocation creates the signing-key value in Secrets Manager. The app's table name is in Parameter Store:

```powershell
$ParameterName = terraform -chdir=infra/terraform output -raw tasks_table_parameter
aws ssm get-parameter --name $ParameterName --region $Region
```

### CodePipeline / CodeBuild / ECR

The pipeline uses an S3 ZIP source (so no GitHub connection or external credential is needed). It runs the tests, builds the container in privileged CodeBuild, and pushes both a unique build-number tag and `latest` to ECR. It intentionally does **not** deploy to EKS automatically.

```powershell
$SourceBucket = terraform -chdir=infra/terraform output -raw pipeline_source_bucket
Compress-Archive -Path .\app -DestinationPath .\source.zip -Force
aws s3 cp .\source.zip "s3://$SourceBucket/source.zip" --region $Region
$PipelineName = terraform -chdir=infra/terraform output -raw pipeline_name
aws codepipeline get-pipeline-state --name $PipelineName --region $Region
```

Wait until the pipeline's Build stage is `Succeeded`, then roll out the immutable image tag it produced:

```powershell
$BuildId = aws codebuild list-builds-for-project `
  --project-name "$PipelineName" --sort-order DESCENDING `
  --query 'ids[0]' --output text --region $Region
$BuildNumber = aws codebuild batch-get-builds --ids $BuildId `
  --query 'builds[0].buildNumber' --output text --region $Region
kubectl set image deployment/taskboard-api "api=${EcrUri}:$BuildNumber" -n taskboard
kubectl rollout status deployment/taskboard-api -n taskboard
```

For repeat builds, create a fresh ZIP and upload it to the same `source.zip` key. Inspect CodeBuild logs in CloudWatch if the pipeline fails.

### CloudWatch, CloudTrail, GuardDuty, WAF, and Route 53

- **CloudWatch:** EKS control-plane logs, Lambda and CodeBuild logs, plus WAF metrics are enabled. Inspect them in the AWS console or:

  ```powershell
  aws logs tail "/aws/eks/$ClusterName/cluster" --since 1h --region $Region
  aws logs tail "/aws/lambda/$LambdaName" --since 1h --region $Region
  ```

- **CloudTrail:** the multi-region management-event trail writes to the private bucket shown by `terraform output cloudtrail_bucket`. Verify `IsLogging` in the CloudTrail console.
- **GuardDuty:** a detector is enabled in the selected region. Review findings in the GuardDuty console; findings depend on account activity and are not guaranteed to appear during the exercise.
- **WAF:** the regional ACL protects the ALB and the CloudFront-scope ACL protects CloudFront. Inspect sampled requests and CloudWatch metrics; the rate rule blocks an IP after the configured request threshold.
- **Route 53:** when both `app_domain` and `route53_zone_id` are supplied, Terraform creates DNS validation records and a CloudFront alias record. Leave both blank if you do not own a domain/hosted zone.
- **KMS:** the customer-managed key encrypts the supported resources listed above. Terraform schedules the key for deletion during teardown using the configured seven-day waiting period.

## 10. Scaling experiments

Observe the pod and node counts:

```powershell
kubectl get hpa,pods,nodes -n taskboard --watch
```

Generate load from a separate terminal using a tool such as `hey` or `k6`, then observe HPA behavior. If pods remain pending after node capacity is exhausted, inspect the Cluster Autoscaler logs:

```powershell
kubectl logs -n kube-system deployment/cluster-autoscaler --tail=100
kubectl describe hpa taskboard-api -n taskboard
```

The app HPA range is 2–6 pods; the node group ASG range is 1–4 `t3.small` instances. The defaults are intentionally small. Scaling and load tests still incur charges.

## 11. Troubleshooting checklist

```powershell
aws sts get-caller-identity
kubectl get nodes
kubectl get pods,svc,ingress,hpa -n taskboard
kubectl describe pod -n taskboard
kubectl logs -n taskboard deployment/taskboard-api --tail=100
kubectl logs -n kube-system deployment/aws-load-balancer-controller --tail=100
terraform -chdir=infra/terraform plan
```

- **EKS API timeout:** check your current public IP against `admin_cidr`, your VPN, and the endpoint security-group/network path.
- **Pods cannot pull the image:** verify the image URI/tag and that the node role has ECR read access.
- **`/readyz` fails:** check `TASKS_TABLE`, the API IRSA annotation, OIDC trust subject, and DynamoDB IAM policy.
- **Ingress has no address:** check the ALB controller pod/IRSA role, public-subnet role tags, and the Ingress WAF ARN.
- **CloudFront returns an error for `/api/*`:** ensure Terraform was re-applied with the actual ALB DNS name and the distribution update is deployed.
- **HPA shows unknown metrics:** wait for metrics-server, then inspect its pods/logs and resource requests.
- **PVC pending:** EBS needs a scheduled pod and the CSI driver; EFS needs the EFS CSI add-on, NFS access, and a valid file-system ID.
- **CodeBuild cannot push:** inspect its CloudWatch log stream, ECR repository name, privileged Docker setting, and role permissions.

## 12. Teardown (do this after practice)

Delete Kubernetes-created load balancers and PVCs before deleting the EKS cluster. This prevents orphaned ALBs/NLBs and releases EBS/EFS claims.

```powershell
kubectl delete -f .\k8s\nlb-service.yaml --ignore-not-found
kubectl delete -f .\k8s\storage-smoke.yaml --ignore-not-found
kubectl delete namespace taskboard --wait=true
terraform -chdir=infra/terraform destroy
```

Review the destroy plan and confirm only this practice stack is selected. Terraform is configured to empty/delete its practice S3 buckets, delete ECR images, and immediately delete the report secret. The KMS key remains **pending deletion for seven days**; cancel the deletion if you intentionally keep the project. CloudFront, EKS, and load-balancer cleanup can take several minutes. Recheck EC2, NAT Gateways, EKS, ELB, EFS, CloudFront, WAF, and S3 in the console for leftovers. Do not delete shared resources or resources belonging to another project.

## 13. Production-hardening discussion

This is an educational reference, not a production-ready service. Before adapting it, consider private EKS API endpoints, NAT per AZ or VPC endpoints, HTTPS/TLS to the ALB origin, authentication and authorization, restrictive CORS, private/admin-only ingress, secrets CSI integration and rotation, immutable artifact promotion, automated gated deployment/rollback, remote encrypted Terraform state with locking, central log retention/alerts, GuardDuty organization configuration, backup/restore tests, EKS version upgrade policy, and tighter IAM permissions. CloudFront and ALB are both public in this learning design.
