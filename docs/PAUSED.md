# Project paused — 2026-08-01

The live AWS deployment was torn down to stop billing. Everything needed to
bring it back is preserved. This doc is the runbook for restarting.

Podium was rebuilt after the pause. It now runs in one container that serves the
interface, the API and the work in the background, so the steps below are fewer
than what was torn down. **Nobody has run them against AWS yet**: the Terraform
files were validated and applied to a pretend AWS, the container was tried on a
quarter of a CPU with 512 MB, and the move of an old database was tested with
made-up rows in the old layout.

## What was destroyed

`terraform destroy` ran against `infra/` (backend: S3 bucket
`rflores-podium-terraform-state`, DynamoDB lock table
`rflores-podium-terraform-locks` — both untouched, they live outside the
Terraform-managed state). This removed:

- ECS cluster, services, and task definitions (app + worker)
- RDS instance `rflores-podium-db`
- EC2 Valkey instance
- VPC, subnets, route tables, security groups, IGW
- KMS key `user_keys` (scheduled deletion — see note below)
- SSM parameters (secrets)
- CloudWatch log group, alarms, SNS topic
- ECR repository (images were disposable — rebuilt on redeploy anyway)

## What was preserved

- **All code and Terraform config** — in this repo, on `main`.
- **`infra/terraform.tfvars`** — local, gitignored, holds the variable
  values (db username, project name, alert email, etc.) used for the last
  apply. Needed to `terraform apply` again with the same config.
- **RDS manual snapshot**: `podium-pause-2026-08-01` in `us-east-1`. Manual
  snapshots persist independently of the instance and of Terraform state —
  they are **not** deleted by `terraform destroy` and cost only storage
  (~$0.095/GB-month, roughly $2/month for this DB). Contains all user
  accounts, conversations, memories, and document metadata as of the pause
  date.
- **S3 uploads bucket** (`rflores-podium-uploads`) — `terraform destroy`
  can't delete a non-empty bucket (no `force_destroy` set), so it was left
  in place along with its 16 uploaded documents. Negligible ongoing cost.

## Known tradeoff: KMS key

The `user_keys` KMS key was destroyed (AWS schedules actual deletion 7-30
days out). It encrypted users' BYOK provider API keys at rest. Any BYOK key
in the RDS snapshot is **permanently undecryptable** once the key is gone —
users will need to re-enter their API keys after restart. Guest sessions are
unaffected (they use the cost-capped system key, not BYOK).

## If you only want your chats back

Podium now also runs on your own computer and keeps its chats there. Bringing the
old ones over needs nothing of the old deployment but its database, for a few
minutes. This too was only tried on a made-up database in the old layout, not on
the snapshot.

1. **Restore the snapshot** under a name of its own, where your computer can reach it:
   ```bash
   aws rds restore-db-instance-from-db-snapshot \
     --db-instance-identifier podium-export \
     --db-snapshot-identifier podium-pause-2026-08-01 \
     --publicly-accessible \
     --region us-east-1
   ```
   Let only your own address in, on port 5432, in the security group it gets.

2. **Find your account.** The name and the password of the database are in
   `infra/terraform.tfvars`, its address is on its page in RDS. This lists the
   accounts and how many chats each has. The old Podium knew people only by the
   id that Clerk gave them, `user_...`.
   ```bash
   uv run --extra hosted python -m scripts.take_out \
     postgresql+asyncpg://<user>:<password>@<address>:5432/assistant
   ```

3. **Take it out.** `S3_BUCKET_NAME` brings the uploaded documents along and
   needs your AWS sign-in.
   ```bash
   S3_BUCKET_NAME=rflores-podium-uploads uv run --extra hosted python -m scripts.take_out \
     postgresql+asyncpg://<user>:<password>@<address>:5432/assistant <your id>
   ```

4. **Import the file** in Podium, in Settings, Your data. API keys are not in it.

5. **Delete the instance** `podium-export` again. The snapshot stays.

## How to restart

Before you begin, make sure `infra/terraform.tfvars` still fits: `clerk_secret_key`
is no longer used (Terraform only warns about it), everything else stays.

1. **Restore the database** from the snapshot instead of letting Terraform
   create a fresh empty one:
   ```bash
   aws rds restore-db-instance-from-db-snapshot \
     --db-instance-identifier rflores-podium-db \
     --db-snapshot-identifier podium-pause-2026-08-01 \
     --region us-east-1
   ```
   Then update `infra/rds.tf` (or import the restored instance into
   Terraform state) so future applies don't try to recreate it.

2. **Re-apply the infra:**
   ```bash
   cd infra
   terraform init
   terraform apply   # uses the existing terraform.tfvars
   ```
   This recreates the VPC, the ECS cluster with one service, ECR repo, KMS key
   (new key — see tradeoff above), SSM parameters, and CloudWatch/SNS
   monitoring. There is no worker and no Valkey any more.

3. **Deploy**: run the workflow `Deploy to AWS` by hand in GitHub's Actions tab.
   It builds the image, pushes it to ECR and starts it. On its first start
   Podium moves the old database to the new layout. This happens in one
   transaction, so a failure leaves the old one as it was. The snapshot stays
   your way back.

4. **Point the site at the container**: in Cloudflare, let the public name of the
   tunnel lead to `http://localhost:8000`, as before. The same address now
   serves the interface too. In Clerk, allow that name. People sign in there
   with the accounts they had, and guests need `guest_jwt_secret` and
   `openai_api_key`.

5. **Retire the page on Vercel**: it only says that Podium is paused
   (`frontend/offline`, `frontend/vercel.json`). Let its domain forward to the
   new address, or delete the project.

## Verifying nothing is still billing

```bash
aws rds describe-db-instances --region us-east-1
aws ecs list-clusters --region us-east-1
aws ec2 describe-instances --region us-east-1 --filters Name=instance-state-name,Values=running
```
All three should come back empty (aside from the untouched Terraform state
bucket/lock table, which cost fractions of a cent).
