# test_setup.py - Test if everything is installed correctly

def test_imports():
    """Test if all required modules can be imported"""
    try:
        import crewai
        print("✅ CrewAI imported successfully")
        
        import git
        print("✅ GitPython imported successfully")
        
        import requests
        print("✅ Requests imported successfully")
        
        import json
        print("✅ JSON module available")
        
        import os
        print("✅ OS module available")
        
        from dotenv import load_dotenv
        print("✅ Python-dotenv imported successfully")
        
        from pydantic import BaseModel, Field
        print("✅ Pydantic imported successfully")
        
        # Test CrewAI components
        from crewai import Agent, Task, Crew
        print("✅ CrewAI core components imported successfully")
        
        from crewai_tools import BaseTool
        print("✅ CrewAI tools imported successfully")
        
        return True
        
    except ImportError as e:
        print(f"❌ Import error: {e}")
        return False
    except Exception as e:
        print(f"❌ Unexpected error: {e}")
        return False

def test_env_file():
    """Test if .env file exists and can be loaded"""
    try:
        from dotenv import load_dotenv
        load_dotenv()
        
        if os.path.exists('.env'):
            print("✅ .env file found")
        else:
            print("⚠️  .env file not found - you'll need to create it")
            
        # Check for required environment variables
        required_vars = ['REPOSITORY_URL', 'DOCKER_USERNAME', 'OPENAI_API_KEY']
        for var in required_vars:
            if os.getenv(var):
                print(f"✅ {var} is set")
            else:
                print(f"⚠️  {var} not set in environment")
                
    except Exception as e:
        print(f"❌ Error checking environment: {e}")

def main():
    print("🔍 Testing CrewAI Docker Agent Setup...")
    print("-" * 50)
    
    # Test imports
    print("Testing module imports:")
    imports_ok = test_imports()
    
    print("\nTesting environment configuration:")
    test_env_file()
    
    print("-" * 50)
    if imports_ok:
        print("🎉 Setup test completed! You're ready to run the agents.")
        print("\nNext steps:")
        print("1. Update the .env file with your actual values")
        print("2. Run: python main_remote.py")
    else:
        print("❌ Setup incomplete. Please install missing modules.")

if __name__ == "__main__":
    main()