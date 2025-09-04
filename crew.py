import os
import subprocess
import yaml
import boto3
from crewai import Agent, Task, Crew, LLM
from datetime import datetime

# === Logger ===
def log(message, log_file):
    timestamp = datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")
    line = f"{timestamp} {message}"
    print(line)
    with open(log_file, "a") as f:
        f.write(line + "\n")

# === Default Dockerfile Template ===
DOCKERFILE_TEMPLATE = """# Auto-generated Dockerfile
FROM python:3.9-slim
WORKDIR /app
COPY requirements.txt .  # Ensure this file exists
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 5000
CMD ["python", "app.py"]
"""

# === Global Variables ===
aws_region = os.getenv("AWS_DEFAULT_REGION", "ap-northeast-1")
aws_account_id = os.getenv("AWS_ACCOUNT_ID", "284818286897")  # Fallback value
ecr_registry_url = f"{aws_account_id}.dkr.ecr.{aws_region}.amazonaws.com"
repository_url = "https://github.com/vaibhaav-nitor/pyhtondeployment"
local_repo_path = "./cloned_repo"
log_file = "crew_output.log"
services = ["api", "db", "app"]

# === ECR Helper Functions ===

def ensure_ecr_repositories():
    """Create ECR repositories if they don't exist"""
    ecr_client = boto3.client('ecr', region_name=aws_region)
    
    for service in services:
        repo_name = f"k8s-{service}"
        try:
            ecr_client.describe_repositories(repositoryNames=[repo_name])
            log(f" ECR repository '{repo_name}' already exists", log_file)
        except ecr_client.exceptions.RepositoryNotFoundException:
            log(f" Creating ECR repository: {repo_name}", log_file)
            try:
                ecr_client.create_repository(
                    repositoryName=repo_name,
                    imageScanningConfiguration={'scanOnPush': True}
                )
                log(f" ECR repository '{repo_name}' created successfully", log_file)
            except ecr_client.exceptions.RepositoryAlreadyExistsException:
                log(f" ECR repository '{repo_name}' already exists (race condition)", log_file)
        except Exception as e:
            log(f" Error checking/creating ECR repository '{repo_name}': {str(e)}", log_file)
            raise

def get_ecr_login_token():
    """Get ECR login token for Docker authentication"""
    ecr_client = boto3.client('ecr', region_name=aws_region)
    response = ecr_client.get_authorization_token()
    token = response['authorizationData'][0]['authorizationToken']
    return token

# === Agent Callback Functions ===

def scan_for_dockerfiles(_):
    if not os.path.exists(local_repo_path):
        log(f" Cloning repository: {repository_url}", log_file)
        subprocess.run(["git", "clone", repository_url, local_repo_path], check=True)
    else:
        log(" Repository already cloned.", log_file)

    for service in services:
        dockerfile_path = os.path.join(local_repo_path, f"{service}/Dockerfile")
        if not os.path.exists(dockerfile_path):
            log(f" Missing Dockerfile at: {dockerfile_path}", log_file)
            os.makedirs(os.path.dirname(dockerfile_path), exist_ok=True)
            with open(dockerfile_path, "w") as f:
                f.write(DOCKERFILE_TEMPLATE)
            log(f" Auto-created Dockerfile for {service}", log_file)
        else:
            log(f" Found Dockerfile: {dockerfile_path}", log_file)

def build_docker_images(_):
    # Ensure ECR repositories exist
    ensure_ecr_repositories()
    
    # Login to ECR
    log(" Logging into AWS ECR...", log_file)
    login_command = f"aws ecr get-login-password --region {aws_region} | docker login --username AWS --password-stdin {ecr_registry_url}"
    subprocess.run(login_command, shell=True, check=True)

    for service in services:
        image_tag = f"{ecr_registry_url}/k8s-{service}:latest"
        log(f" Building Docker image for {service}: {image_tag}", log_file)
        subprocess.run([
            "docker", "build", 
            "-t", f"k8s-{service}",
            "-t", image_tag,
            service
        ], cwd=local_repo_path, check=True)

def push_docker_images(_):
    for service in services:
        image_tag = f"{ecr_registry_url}/k8s-{service}:latest"
        log(f" Pushing image {image_tag} to AWS ECR", log_file)
        subprocess.run(["docker", "push", image_tag], check=True)

def launch_with_docker_compose(_):
    compose_content = {
        "version": "3.8",
        "services": {
            service: {
                "image": f"{ecr_registry_url}/k8s-{service}:latest",
                "ports": [f"500{index + 1}:500{index + 1}"]
            }
            for index, service in enumerate(services)
        }
    }

    compose_file_path = os.path.join(local_repo_path, "docker-compose.yml")
    with open(compose_file_path, "w") as f:
        yaml.dump(compose_content, f)
    log(f" docker-compose.yml created at {compose_file_path}", log_file)

    log(" Launching services with docker-compose...", log_file)
    subprocess.run(["docker-compose", "up", "-d"], cwd=local_repo_path, check=True)
    log(" docker-compose services launched", log_file)

# === Crew Setup ===

def GitHubRepoScannerCrew():
    open(log_file, "w").close()  # Clear log file

    # Validate required environment variables
    if not aws_account_id:
        raise ValueError("AWS_ACCOUNT_ID environment variable is required")

    # Configure LLM
    llm = LLM(
        model="azure/gpt-4o",  # or "azure/gpt-35-turbo" based on your Azure deployment
        api_base=os.getenv("AZURE_API_BASE"),
        api_key=os.getenv("AZURE_API_KEY"),
        api_version=os.getenv("AZURE_API_VERSION")
    )

    # Define agents with LLM configuration
    scanner = Agent(
        role="Scanner", 
        goal="Check for Dockerfiles", 
        backstory="Scans repo for Dockerfiles", 
        verbose=True,
        llm=llm
    )
    builder = Agent(
        role="Builder", 
        goal="Build Docker images", 
        backstory="Builds all Docker containers for AWS ECR", 
        verbose=True,
        llm=llm
    )
    pusher = Agent(
        role="Pusher", 
        goal="Push Docker images to AWS ECR", 
        backstory="Handles pushing to AWS Elastic Container Registry", 
        verbose=True,
        llm=llm
    )
    composer = Agent(
        role="Composer", 
        goal="Orchestrate services using Docker Compose", 
        backstory="Launches containers from ECR images", 
        verbose=True,
        llm=llm
    )

    # Define tasks with callbacks
    scan_task = Task(
        description="Scan for Dockerfiles in the repo", 
        expected_output="Dockerfiles verified", 
        agent=scanner, 
        callback=scan_for_dockerfiles
    )
    build_task = Task(
        description="Build Docker images for API, DB, and App and prepare for ECR", 
        expected_output="Docker images built and tagged for ECR", 
        agent=builder, 
        callback=build_docker_images
    )
    push_task = Task(
        description="Push images to AWS ECR", 
        expected_output="Docker images pushed to ECR", 
        agent=pusher, 
        callback=push_docker_images
    )
    compose_task = Task(
        description="Run docker-compose to launch all services from ECR", 
        expected_output="Services running from ECR images", 
        agent=composer, 
        callback=launch_with_docker_compose
    )

    return Crew(
        agents=[scanner, builder, pusher, composer],
        tasks=[scan_task, build_task, push_task, compose_task],
        verbose=True
    )

# === Entry Point ===
if __name__ == "__main__":
    crew = GitHubRepoScannerCrew()
    crew.kickoff()





# import os
# import subprocess
# import yaml
# import boto3
# from crewai import Agent, Task, Crew, LLM
# from datetime import datetime

# # === Logger ===
# def log(message, log_file):
#     timestamp = datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")
#     line = f"{timestamp} {message}"
#     print(line)
#     with open(log_file, "a") as f:
#         f.write(line + "\n")

# # === Default Dockerfile Template ===
# DOCKERFILE_TEMPLATE = """# Auto-generated Dockerfile
# FROM python:3.9-slim
# WORKDIR /app
# COPY requirements.txt .  # Ensure this file exists
# RUN pip install --no-cache-dir -r requirements.txt
# COPY . .
# EXPOSE 5000
# CMD ["python", "app.py"]
# """

# # === Global Variables ===
# aws_region = os.getenv("AWS_DEFAULT_REGION", "ap-northeast-1")
# aws_account_id = os.getenv("AWS_ACCOUNT_ID", "284818286897")  # Fallback value
# ecr_registry_url = f"{aws_account_id}.dkr.ecr.{aws_region}.amazonaws.com"
# repository_url = "https://github.com/vaibhaav-nitor/pyhtondeployment"
# local_repo_path = "./cloned_repo"
# log_file = "crew_output.log"
# services = ["api", "db", "app"]

# # === ECR Helper Functions ===

# def ensure_ecr_repositories():
#     """Create ECR repositories if they don't exist"""
#     ecr_client = boto3.client('ecr', region_name=aws_region)
    
#     for service in services:
#         repo_name = f"k8s-{service}"
#         try:
#             ecr_client.describe_repositories(repositoryNames=[repo_name])
#             log(f" ECR repository '{repo_name}' already exists", log_file)
#         except ecr_client.exceptions.RepositoryNotFound:
#             log(f" Creating ECR repository: {repo_name}", log_file)
#             ecr_client.create_repository(
#                 repositoryName=repo_name,
#                 imageScanningConfiguration={'scanOnPush': True}
#             )
#             log(f" ECR repository '{repo_name}' created successfully", log_file)

# def get_ecr_login_token():
#     """Get ECR login token for Docker authentication"""
#     ecr_client = boto3.client('ecr', region_name=aws_region)
#     response = ecr_client.get_authorization_token()
#     token = response['authorizationData'][0]['authorizationToken']
#     return token

# # === Agent Callback Functions ===

# def scan_for_dockerfiles(_):
#     if not os.path.exists(local_repo_path):
#         log(f" Cloning repository: {repository_url}", log_file)
#         subprocess.run(["git", "clone", repository_url, local_repo_path], check=True)
#     else:
#         log(" Repository already cloned.", log_file)

#     for service in services:
#         dockerfile_path = os.path.join(local_repo_path, f"{service}/Dockerfile")
#         if not os.path.exists(dockerfile_path):
#             log(f" Missing Dockerfile at: {dockerfile_path}", log_file)
#             os.makedirs(os.path.dirname(dockerfile_path), exist_ok=True)
#             with open(dockerfile_path, "w") as f:
#                 f.write(DOCKERFILE_TEMPLATE)
#             log(f" Auto-created Dockerfile for {service}", log_file)
#         else:
#             log(f" Found Dockerfile: {dockerfile_path}", log_file)

# def build_docker_images(_):
#     # Ensure ECR repositories exist
#     ensure_ecr_repositories()
    
#     # Login to ECR
#     log(" Logging into AWS ECR...", log_file)
#     login_command = f"aws ecr get-login-password --region {aws_region} | docker login --username AWS --password-stdin {ecr_registry_url}"
#     subprocess.run(login_command, shell=True, check=True)

#     for service in services:
#         image_tag = f"{ecr_registry_url}/k8s-{service}:latest"
#         log(f" Building Docker image for {service}: {image_tag}", log_file)
#         subprocess.run([
#             "docker", "build", 
#             "-t", f"k8s-{service}",
#             "-t", image_tag,
#             service
#         ], cwd=local_repo_path, check=True)

# def push_docker_images(_):
#     for service in services:
#         image_tag = f"{ecr_registry_url}/k8s-{service}:latest"
#         log(f" Pushing image {image_tag} to AWS ECR", log_file)
#         subprocess.run(["docker", "push", image_tag], check=True)

# def launch_with_docker_compose(_):
#     compose_content = {
#         "version": "3.8",
#         "services": {
#             service: {
#                 "image": f"{ecr_registry_url}/k8s-{service}:latest",
#                 "ports": [f"500{index + 1}:500{index + 1}"]
#             }
#             for index, service in enumerate(services)
#         }
#     }

#     compose_file_path = os.path.join(local_repo_path, "docker-compose.yml")
#     with open(compose_file_path, "w") as f:
#         yaml.dump(compose_content, f)
#     log(f" docker-compose.yml created at {compose_file_path}", log_file)

#     log(" Launching services with docker-compose...", log_file)
#     subprocess.run(["docker-compose", "up", "-d"], cwd=local_repo_path, check=True)
#     log(" docker-compose services launched", log_file)

# # === Crew Setup ===

# def GitHubRepoScannerCrew():
#     open(log_file, "w").close()  # Clear log file

#     # Validate required environment variables
#     if not aws_account_id:
#         raise ValueError("AWS_ACCOUNT_ID environment variable is required")

#     # Configure LLM
#     llm = LLM(
#         model="azure/gpt-4o",  # or "azure/gpt-35-turbo" based on your Azure deployment
#         api_base=os.getenv("AZURE_API_BASE"),
#         api_key=os.getenv("AZURE_API_KEY"),
#         api_version=os.getenv("AZURE_API_VERSION")
#     )

#     # Define agents with LLM configuration
#     scanner = Agent(
#         role="Scanner", 
#         goal="Check for Dockerfiles", 
#         backstory="Scans repo for Dockerfiles", 
#         verbose=True,
#         llm=llm
#     )
#     builder = Agent(
#         role="Builder", 
#         goal="Build Docker images", 
#         backstory="Builds all Docker containers for AWS ECR", 
#         verbose=True,
#         llm=llm
#     )
#     pusher = Agent(
#         role="Pusher", 
#         goal="Push Docker images to AWS ECR", 
#         backstory="Handles pushing to AWS Elastic Container Registry", 
#         verbose=True,
#         llm=llm
#     )
#     composer = Agent(
#         role="Composer", 
#         goal="Orchestrate services using Docker Compose", 
#         backstory="Launches containers from ECR images", 
#         verbose=True,
#         llm=llm
#     )

#     # Define tasks with callbacks
#     scan_task = Task(
#         description="Scan for Dockerfiles in the repo", 
#         expected_output="Dockerfiles verified", 
#         agent=scanner, 
#         callback=scan_for_dockerfiles
#     )
#     build_task = Task(
#         description="Build Docker images for API, DB, and App and prepare for ECR", 
#         expected_output="Docker images built and tagged for ECR", 
#         agent=builder, 
#         callback=build_docker_images
#     )
#     push_task = Task(
#         description="Push images to AWS ECR", 
#         expected_output="Docker images pushed to ECR", 
#         agent=pusher, 
#         callback=push_docker_images
#     )
#     compose_task = Task(
#         description="Run docker-compose to launch all services from ECR", 
#         expected_output="Services running from ECR images", 
#         agent=composer, 
#         callback=launch_with_docker_compose
#     )

#     return Crew(
#         agents=[scanner, builder, pusher, composer],
#         tasks=[scan_task, build_task, push_task, compose_task],
#         verbose=True
#     )

# # === Entry Point ===
# if __name__ == "__main__":
#     crew = GitHubRepoScannerCrew()
#     crew.kickoff()






# import os
# import subprocess
# import yaml
# import boto3
# from crewai import Agent, Task, Crew, LLM
# from datetime import datetime

# # === Logger ===
# def log(message, log_file):
#     timestamp = datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")
#     line = f"{timestamp} {message}"
#     print(line)
#     with open(log_file, "a") as f:
#         f.write(line + "\n")

# # === Default Dockerfile Template ===
# DOCKERFILE_TEMPLATE = """# Auto-generated Dockerfile
# FROM python:3.9-slim
# WORKDIR /app
# COPY requirements.txt .  # Ensure this file exists
# RUN pip install --no-cache-dir -r requirements.txt
# COPY . .
# EXPOSE 5000
# CMD ["python", "app.py"]
# """

# # === Global Variables ===
# aws_region = os.getenv("Tokyo", "ap-northeast-1")
# aws_account_id = os.getenv("284818286897")
# ecr_registry_url = f"{aws_account_id}.dkr.ecr.{aws_region}.amazonaws.com"
# repository_url = "https://github.com/vaibhaav-nitor/pyhtondeployment"
# local_repo_path = "./cloned_repo"
# log_file = "crew_output.log"
# services = ["api", "db", "app"]

# # === ECR Helper Functions ===

# def ensure_ecr_repositories():
#     """Create ECR repositories if they don't exist"""
#     ecr_client = boto3.client('ecr', region_name=aws_region)
    
#     for service in services:
#         repo_name = f"k8s-{service}"
#         try:
#             ecr_client.describe_repositories(repositoryNames=[repo_name])
#             log(f" ECR repository '{repo_name}' already exists", log_file)
#         except ecr_client.exceptions.RepositoryNotFound:
#             log(f" Creating ECR repository: {repo_name}", log_file)
#             ecr_client.create_repository(
#                 repositoryName=repo_name,
#                 imageScanningConfiguration={'scanOnPush': True}
#             )
#             log(f" ECR repository '{repo_name}' created successfully", log_file)

# def get_ecr_login_token():
#     """Get ECR login token for Docker authentication"""
#     ecr_client = boto3.client('ecr', region_name=aws_region)
#     response = ecr_client.get_authorization_token()
#     token = response['authorizationData'][0]['authorizationToken']
#     return token

# # === Agent Callback Functions ===

# def scan_for_dockerfiles(_):
#     if not os.path.exists(local_repo_path):
#         log(f" Cloning repository: {repository_url}", log_file)
#         subprocess.run(["git", "clone", repository_url, local_repo_path], check=True)
#     else:
#         log(" Repository already cloned.", log_file)

#     for service in services:
#         dockerfile_path = os.path.join(local_repo_path, f"{service}/Dockerfile")
#         if not os.path.exists(dockerfile_path):
#             log(f" Missing Dockerfile at: {dockerfile_path}", log_file)
#             os.makedirs(os.path.dirname(dockerfile_path), exist_ok=True)
#             with open(dockerfile_path, "w") as f:
#                 f.write(DOCKERFILE_TEMPLATE)
#             log(f" Auto-created Dockerfile for {service}", log_file)
#         else:
#             log(f" Found Dockerfile: {dockerfile_path}", log_file)

# def build_docker_images(_):
#     # Ensure ECR repositories exist
#     ensure_ecr_repositories()
    
#     # Login to ECR
#     log(" Logging into AWS ECR...", log_file)
#     login_command = f"aws ecr get-login-password --region {aws_region} | docker login --username AWS --password-stdin {ecr_registry_url}"
#     subprocess.run(login_command, shell=True, check=True)

#     for service in services:
#         image_tag = f"{ecr_registry_url}/k8s-{service}:latest"
#         log(f" Building Docker image for {service}: {image_tag}", log_file)
#         subprocess.run([
#             "docker", "build", 
#             "-t", f"k8s-{service}",
#             "-t", image_tag,
#             service
#         ], cwd=local_repo_path, check=True)

# def push_docker_images(_):
#     for service in services:
#         image_tag = f"{ecr_registry_url}/k8s-{service}:latest"
#         log(f" Pushing image {image_tag} to AWS ECR", log_file)
#         subprocess.run(["docker", "push", image_tag], check=True)

# def launch_with_docker_compose(_):
#     compose_content = {
#         "version": "3.8",
#         "services": {
#             service: {
#                 "image": f"{ecr_registry_url}/k8s-{service}:latest",
#                 "ports": [f"500{index + 1}:500{index + 1}"]
#             }
#             for index, service in enumerate(services)
#         }
#     }

#     compose_file_path = os.path.join(local_repo_path, "docker-compose.yml")
#     with open(compose_file_path, "w") as f:
#         yaml.dump(compose_content, f)
#     log(f" docker-compose.yml created at {compose_file_path}", log_file)

#     log(" Launching services with docker-compose...", log_file)
#     subprocess.run(["docker-compose", "up", "-d"], cwd=local_repo_path, check=True)
#     log(" docker-compose services launched", log_file)

# # === Crew Setup ===

# def GitHubRepoScannerCrew():
#     open(log_file, "w").close()  # Clear log file

#     # Validate required environment variables
#     if not aws_account_id:
#         raise ValueError("AWS_ACCOUNT_ID environment variable is required")

#     # Configure LLM
#     llm = LLM(
#         model="azure/gpt-4o",  # or "azure/gpt-35-turbo" based on your Azure deployment
#         api_base=os.getenv("AZURE_API_BASE"),
#         api_key=os.getenv("AZURE_API_KEY"),
#         api_version=os.getenv("AZURE_API_VERSION")
#     )

#     # Define agents with LLM configuration
#     scanner = Agent(
#         role="Scanner", 
#         goal="Check for Dockerfiles", 
#         backstory="Scans repo for Dockerfiles", 
#         verbose=True,
#         llm=llm
#     )
#     builder = Agent(
#         role="Builder", 
#         goal="Build Docker images", 
#         backstory="Builds all Docker containers for AWS ECR", 
#         verbose=True,
#         llm=llm
#     )
#     pusher = Agent(
#         role="Pusher", 
#         goal="Push Docker images to AWS ECR", 
#         backstory="Handles pushing to AWS Elastic Container Registry", 
#         verbose=True,
#         llm=llm
#     )
#     composer = Agent(
#         role="Composer", 
#         goal="Orchestrate services using Docker Compose", 
#         backstory="Launches containers from ECR images", 
#         verbose=True,
#         llm=llm
#     )

#     # Define tasks with callbacks
#     scan_task = Task(
#         description="Scan for Dockerfiles in the repo", 
#         expected_output="Dockerfiles verified", 
#         agent=scanner, 
#         callback=scan_for_dockerfiles
#     )
#     build_task = Task(
#         description="Build Docker images for API, DB, and App and prepare for ECR", 
#         expected_output="Docker images built and tagged for ECR", 
#         agent=builder, 
#         callback=build_docker_images
#     )
#     push_task = Task(
#         description="Push images to AWS ECR", 
#         expected_output="Docker images pushed to ECR", 
#         agent=pusher, 
#         callback=push_docker_images
#     )
#     compose_task = Task(
#         description="Run docker-compose to launch all services from ECR", 
#         expected_output="Services running from ECR images", 
#         agent=composer, 
#         callback=launch_with_docker_compose
#     )

#     return Crew(
#         agents=[scanner, builder, pusher, composer],
#         tasks=[scan_task, build_task, push_task, compose_task],
#         verbose=True
#     )

# # === Entry Point ===
# if __name__ == "__main__":
#     crew = GitHubRepoScannerCrew()
#     crew.kickoff()







# import os
# import subprocess
# import yaml
# from crewai import Agent, Task, Crew, LLM
# from datetime import datetime

# # === Logger ===
# def log(message, log_file):
#     timestamp = datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")
#     line = f"{timestamp} {message}"
#     print(line)
#     with open(log_file, "a") as f:
#         f.write(line + "\n")

# # === Default Dockerfile Template ===
# DOCKERFILE_TEMPLATE = """# Auto-generated Dockerfile
# FROM python:3.9-slim
# WORKDIR /app
# COPY requirements.txt .  # Ensure this file exists
# RUN pip install --no-cache-dir -r requirements.txt
# COPY . .
# EXPOSE 5000
# CMD ["python", "app.py"]
# """

# # === Global Variables ===
# dockerhub_user = os.getenv("DOCKERHUB_USERNAME")
# dockerhub_pass = os.getenv("DOCKERHUB_PASSWORD")
# repository_url = "https://github.com/vaibhaav-nitor/pyhtondeployment"
# local_repo_path = "./cloned_repo"
# log_file = "crew_output.log"
# services = ["api", "db", "app"]

# # === Agent Callback Functions ===

# def scan_for_dockerfiles(_):
#     if not os.path.exists(local_repo_path):
#         log(f" Cloning repository: {repository_url}", log_file)
#         subprocess.run(["git", "clone", repository_url, local_repo_path], check=True)
#     else:
#         log(" Repository already cloned.", log_file)

#     for service in services:
#         dockerfile_path = os.path.join(local_repo_path, f"{service}/Dockerfile")
#         if not os.path.exists(dockerfile_path):
#             log(f" Missing Dockerfile at: {dockerfile_path}", log_file)
#             os.makedirs(os.path.dirname(dockerfile_path), exist_ok=True)
#             with open(dockerfile_path, "w") as f:
#                 f.write(DOCKERFILE_TEMPLATE)
#             log(f" Auto-created Dockerfile for {service}", log_file)
#         else:
#             log(f" Found Dockerfile: {dockerfile_path}", log_file)

# def build_docker_images(_):
#     log(" Logging into DockerHub...", log_file)
#     subprocess.run(
#         ["docker", "login", "-u", dockerhub_user, "--password-stdin"],
#         input=dockerhub_pass.encode(),
#         check=True
#     )

#     for service in services:
#         log(f" Building Docker image for {service}", log_file)
#         subprocess.run(["docker", "build", "-t", f"{dockerhub_user}/k8s-{service}", service], cwd=local_repo_path, check=True)

# def push_docker_images(_):
#     for service in services:
#         log(f" Pushing image {dockerhub_user}/k8s-{service} to DockerHub", log_file)
#         subprocess.run(["docker", "push", f"{dockerhub_user}/k8s-{service}"], check=True)

# def launch_with_docker_compose(_):
#     compose_content = {
#         "version": "3.8",
#         "services": {
#             service: {
#                 "image": f"{dockerhub_user}/k8s-{service}",
#                 "ports": [f"500{index + 1}:500{index + 1}"]
#             }
#             for index, service in enumerate(services)
#         }
#     }

#     compose_file_path = os.path.join(local_repo_path, "docker-compose.yml")
#     with open(compose_file_path, "w") as f:
#         yaml.dump(compose_content, f)
#     log(f" docker-compose.yml created at {compose_file_path}", log_file)

#     log(" Launching services with docker-compose...", log_file)
#     subprocess.run(["docker-compose", "up", "-d"], cwd=local_repo_path, check=True)
#     log(" docker-compose services launched", log_file)

# # === Crew Setup ===

# def GitHubRepoScannerCrew():
#     open(log_file, "w").close()  # Clear log file

#     # Configure LLM
#     llm = LLM(
#     model="azure/gpt-4o",  # or "azure/gpt-35-turbo" based on your Azure deployment
#     api_base=os.getenv("AZURE_API_BASE"),
#     api_key=os.getenv("AZURE_API_KEY"),
#     api_version=os.getenv("AZURE_API_VERSION")
#     )


#     # Define agents with LLM configuration
#     scanner = Agent(
#         role="Scanner", 
#         goal="Check for Dockerfiles", 
#         backstory="Scans repo for Dockerfiles", 
#         verbose=True,
#         llm=llm
#     )
#     builder = Agent(
#         role="Builder", 
#         goal="Build Docker images", 
#         backstory="Builds all Docker containers", 
#         verbose=True,
#         llm=llm
#     )
#     pusher = Agent(
#         role="Pusher", 
#         goal="Push Docker images to DockerHub", 
#         backstory="Handles pushing to registry", 
#         verbose=True,
#         llm=llm
#     )
#     composer = Agent(
#         role="Composer", 
#         goal="Orchestrate services using Docker Compose", 
#         backstory="Launches containers", 
#         verbose=True,
#         llm=llm
#     )

#     # Define tasks with callbacks
#     scan_task = Task(
#         description="Scan for Dockerfiles in the repo", 
#         expected_output="Dockerfiles verified", 
#         agent=scanner, 
#         callback=scan_for_dockerfiles
#     )
#     build_task = Task(
#         description="Build Docker images for API, DB, and App", 
#         expected_output="Docker images built", 
#         agent=builder, 
#         callback=build_docker_images
#     )
#     push_task = Task(
#         description="Push images to DockerHub", 
#         expected_output="Docker images pushed", 
#         agent=pusher, 
#         callback=push_docker_images
#     )
#     compose_task = Task(
#         description="Run docker-compose to launch all services", 
#         expected_output="Services running", 
#         agent=composer, 
#         callback=launch_with_docker_compose
#     )

#     return Crew(
#         agents=[scanner, builder, pusher, composer],
#         tasks=[scan_task, build_task, push_task, compose_task],
#         verbose=True
#     )

# # === Entry Point ===
# if __name__ == "__main__":
#     crew = GitHubRepoScannerCrew()
#     crew.kickoff()