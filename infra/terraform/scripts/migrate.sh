#!/bin/sh
# Called only by a future Terraform apply. A failed migration blocks service startup.
set -eu
export AWS_PAGER=""
task=$(aws ecs run-task --cluster "$CLUSTER" --task-definition "$TASK_DEFINITION" \
  --launch-type FARGATE --platform-version 1.4.0 --network-configuration "$TASK_NETWORK" \
  --query 'tasks[0].taskArn' --output text)
case "$task" in
  arn:*) ;;
  *) echo "ECS did not start a migration task." >&2; exit 1 ;;
esac
echo "Waiting for migration task $task"
aws ecs wait tasks-stopped --cluster "$CLUSTER" --tasks "$task"
code=$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$task" \
  --query "tasks[0].containers[?name=='migrate'].exitCode | [0]" --output text)
if [ "$code" != 0 ]; then
  echo "Migration did not complete successfully (exit $code). See the migration logs." >&2
  exit 1
fi
