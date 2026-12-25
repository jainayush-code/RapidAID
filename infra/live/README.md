# The live demo

One server on AWS with everything on it, HTTPS, nightly backups and spending alerts. For a demo
this is enough. It is not highly available: if the server stops, the demo stops.

```
visitor --HTTPS--> Caddy --> web, API, tracking --> PostgreSQL, Redis, Kafka
                                                        |
                                    nightly backup --> S3 (kept for 14 days)
```

## What it costs

About 23 US dollars a month in Mumbai when this was written: two thirds of it for the t3.small
server, the rest for its disk and address. Check the current price in the AWS calculator first. New
AWS accounts may have free credits. `terraform destroy` ends all of it.

A t3 server may use its processors fully only on saved-up credits. Building spends them, so the site
can be slow for a while after the first start. Without visitors the system needs 18% of one
processor, and the server earns credits below 40%.

The programs use about 1.1 GB of the server's 2 GB. Building uses more, so the first start and each
update are slow. If it struggles, add `-var instance_type=t3.medium` (about 40 dollars a month).

## Start it

You need an AWS account, the [AWS CLI](https://aws.amazon.com/cli/) signed in to it, and
[Terraform](https://developer.hashicorp.com/terraform/install).

```
cd infra/live
terraform init
terraform apply -var alert_email=YOU@example.com
```

Terraform writes down what it made in `terraform.tfstate`. Keep that file: without it, removing
everything has to be done by hand.

Read the plan before typing `yes`. After about 15 minutes the address it prints is live.
The certificate, secrets, tables and demo city are made on the first start.

For your own domain, add `-var domain=demo.example.com` and point its A record at `server_ip`.

## Look after it

| To | Do |
|---|---|
| Open a shell | The `open_a_shell` command that Terraform prints. There is no SSH port |
| Put the newest version live | `sudo /opt/rapidaid/infra/live/deploy.sh` |
| Read the administrator's password | `aws ssm get-parameter --with-decryption --name /rapidaid/ADMIN_PASSWORD` |
| Make a backup now | `sudo /opt/rapidaid/infra/live/backup.sh` |
| Restore a backup | `sudo /opt/rapidaid/infra/live/restore.sh FILE.dump` |
| Remove everything | Empty the backup bucket, then `terraform destroy`. The secrets stay in Parameter Store |

## How it is protected

- Only ports 80 and 443 are open. Databases can be reached by the programs only.
- Secrets are made on the server and kept encrypted in Parameter Store. They are not in Git and
  not in Terraform's state.
- Visitors share the demo accounts, but never the administrator's. Medical notes are not kept.
- The server may read and write its own secrets and backups, and nothing else in the account.

## Try it without AWS

The same files run on one computer, with a certificate the browser will warn about. Put a value
for each name used in `compose.yml` into a file, with `SITE=localhost`, and run this from the
main folder:

```
docker compose --env-file FILE -f docker-compose.yml -f infra/live/compose.yml --profile demo --profile sos up --build
```
