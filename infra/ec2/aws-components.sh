#!/usr/bin/env bash
# One-time setup by an AWS admin, for example in CloudShell: lets the instance's
# existing role read the components and photos that deploy.sh downloads. Nothing else.
# Run it before the first deploy that needs the components, or that deploy stops.
# Usage: aws-components.sh <instance id>
set -euo pipefail
instance=$1
bucket=grigo-$(aws sts get-caller-identity --query Account --output text)-components
profile=$(aws ec2 describe-instances --region ap-northeast-2 --instance-ids "$instance" \
  --query 'Reservations[0].Instances[0].IamInstanceProfile.Arn' --output text)
if [ "$profile" = None ]; then echo "The instance has no role"; exit 1; fi
role=$(aws iam get-instance-profile --instance-profile-name "${profile##*/}" \
  --query 'InstanceProfile.Roles[0].RoleName' --output text)
aws s3api head-bucket --bucket "$bucket"
aws iam put-role-policy --role-name "$role" --policy-name read-components --policy-document '{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": "s3:GetObject", "Resource": [
      "arn:aws:s3:::'"$bucket"'/releases/*", "arn:aws:s3:::'"$bucket"'/images/*"]}
  ]
}'
echo "$role can now read the component releases."
