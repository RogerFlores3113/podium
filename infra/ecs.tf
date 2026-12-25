resource "aws_ecs_cluster" "main" {
  name = "${var.project_name}-cluster"

  setting {
    name  = "containerInsights"
    value = "disabled" # Enable later if you want detailed metrics ($$$)
  }

  tags = {
    Name = "${var.project_name}-cluster"
  }
}

# CloudWatch log group for container logs
resource "aws_cloudwatch_log_group" "app" {
  name              = "/ecs/${var.project_name}"
  retention_in_days = 14

  tags = {
    Name = "${var.project_name}-logs"
  }
}

# Construct the DATABASE_URL from RDS outputs
locals {
  database_url = "postgresql+asyncpg://${var.db_username}:${var.db_password}@${aws_db_instance.main.endpoint}/assistant"
}

# --- Podium: interface, API and background work in one container ---

resource "aws_ecs_task_definition" "app" {
  family                   = "${var.project_name}-app"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([
    {
      name  = "app"
      image = "${aws_ecr_repository.app.repository_url}:latest"
      command = [
        "uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000",
        "--no-access-log", "--timeout-graceful-shutdown", "10"
      ]

      portMappings = [
        {
          containerPort = 8000
          protocol      = "tcp"
        }
      ]

      environment = [
        { name = "DATABASE_URL", value = local.database_url },
        { name = "S3_BUCKET_NAME", value = aws_s3_bucket.uploads.id },
        { name = "AWS_DEFAULT_REGION", value = var.aws_region },
        { name = "KMS_KEY_ID", value = aws_kms_key.user_keys.key_id },
        { name = "CLERK_JWKS_URL", value = var.clerk_jwks_url },
      ]

      secrets = [
        {
          name      = "OPENAI_API_KEY"
          valueFrom = aws_ssm_parameter.openai_api_key.arn
        },
        {
          name      = "TAVILY_API_KEY"
          valueFrom = aws_ssm_parameter.tavily_api_key.arn
        },
        {
          name      = "E2B_API_KEY"
          valueFrom = aws_ssm_parameter.e2b_api_key.arn
        },
        {
          name      = "GUEST_JWT_SECRET"
          valueFrom = aws_ssm_parameter.guest_jwt_secret.arn
        }
      ]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.app.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "app"
        }
      }

      healthCheck = {
        command     = ["CMD", "python", "-c", "import urllib.request as r; r.urlopen('http://localhost:8000/api/health')"]
        interval    = 30
        timeout     = 5
        retries     = 3
        startPeriod = 60
      }
    },
    {
      name      = "cloudflared"
      image     = "cloudflare/cloudflared:latest"
      essential = true
      command   = ["tunnel", "--no-autoupdate", "run"]

      secrets = [
        {
          name      = "TUNNEL_TOKEN"
          valueFrom = aws_ssm_parameter.cloudflare_tunnel_token.arn
        }
      ]

      dependsOn = [
        {
          containerName = "app"
          condition     = "HEALTHY"
        }
      ]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.app.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "cloudflared"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "app" {
  name                   = "${var.project_name}-app"
  cluster                = aws_ecs_cluster.main.id
  task_definition        = aws_ecs_task_definition.app.arn
  desired_count          = 1 # running replies live in the memory of one process
  launch_type            = "FARGATE"
  enable_execute_command = true

  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.ecs.id]
    assign_public_ip = true
  }

  # The old task ends before the new one starts, so that there are never two
  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100

  # Force new deployment when task definition changes
  force_new_deployment = true
}
