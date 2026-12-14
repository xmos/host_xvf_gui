// This file relates to internal XMOS infrastructure and should be ignored by external users

@Library('xmos_jenkins_shared_library@v0.56.0') _

getApproval()

// Check out this repository into WORKSPACE/REPO_NAME on the current agent.
def checkoutRepo() {
  println "Stage running on ${env.NODE_NAME}"
  def (server, user, repo) = extractFromScmUrl()
  env.REPO_NAME = repo
  dir(REPO_NAME) {
    checkoutScmShallow()
  }
}

// Run the host test suite in a fresh venv. --require-gui makes the window tests
// fail, rather than skip, if the agent's Python has no working Tk or display.
def runHostTests(String launcher = '') {
  dir("${REPO_NAME}/tests") {
    createVenv(reqFile: 'requirements.txt')
    withVenv {
      try {
        sh "${launcher} python -m pytest -v --require-gui --junitxml=pytest_result.xml"
      } finally {
        if (fileExists('pytest_result.xml')) {
          junit 'pytest_result.xml'
        }
      }
    }
  }
}

pipeline {

  agent none

  parameters {
    string(
      name: 'TOOLS_VERSION',
      defaultValue: '15.3.1',
      description: 'The XTC tools version; the repository checks compare it with README.rst'
    )
    string(
      name: 'XMOSDOC_VERSION',
      defaultValue: 'v8.0.0',
      description: 'The xmosdoc version'
    )
    string(
      name: 'INFR_APPS_VERSION',
      defaultValue: 'v4.0.0',
      description: 'The infr_apps version'
    )
  }
  options {
    skipDefaultCheckout()
    timestamps()
    buildDiscarder(xmosDiscardBuildSettings(onlyArtifacts = false))
  }

  stages {
    stage('🏗️ Build and test') {
      parallel {
        stage('Checks, docs and package') {
          agent {
            label 'x86_64 && linux && documentation'
          }
          stages {
            stage('Checkout') {
              steps {
                script { checkoutRepo() }
              }
            }
            stage('Repo checks') {
              steps {
                runRepoChecks(repo_dir: "${WORKSPACE}/${REPO_NAME}")
              }
            }
            stage('Documentation') {
              steps {
                dir(REPO_NAME) {
                  buildDocs()
                }
              }
            }
            stage('Package') {
              steps {
                dir(REPO_NAME) {
                  createVenv()
                  withVenv {
                    sh 'pip install build==1.6.1'
                    sh 'python -m build'
                    // Install the wheel into a clean venv to check that it is complete
                    sh 'python -m venv wheel_check'
                    sh 'wheel_check/bin/pip install dist/*.whl'
                    sh 'wheel_check/bin/host_xvf_gui --version'
                  }
                  archiveArtifacts artifacts: 'dist/*', fingerprint: true
                }
              }
            }
          }
          post {
            cleanup {
              xcoreCleanSandbox()
            }
          }
        }

        stage('Tests: Linux') {
          agent {
            label 'x86_64 && linux'
          }
          steps {
            script {
              checkoutRepo()
              runHostTests('xvfb-run -a')  // the window tests need an X display
            }
          }
          post {
            cleanup {
              xcoreCleanSandbox()
            }
          }
        }

        stage('Tests: macOS') {
          agent {
            label 'arm64 && macos'
          }
          steps {
            script {
              checkoutRepo()
              runHostTests()
            }
          }
          post {
            cleanup {
              xcoreCleanSandbox()
            }
          }
        }

        stage('Tests: Windows') {
          agent {
            label 'x86_64 && windows'
          }
          steps {
            script {
              checkoutRepo()
              runHostTests()
            }
          }
          post {
            cleanup {
              xcoreCleanSandbox()
            }
          }
        }
      } // parallel
    } // stage 'Build and test'

    stage('🚀 Release') {
      when {
        expression { triggerRelease.isReleasable() }
      }
      steps {
        triggerRelease()
      }
    }
  }
}
