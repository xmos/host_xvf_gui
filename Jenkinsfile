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

// Run the host test suite in a fresh venv. With requireGui, --require-gui makes
// the window tests fail, rather than skip, if Tk cannot open a window.
def runHostTests(boolean requireGui) {
  def guiOption = requireGui ? '--require-gui' : ''
  dir("${REPO_NAME}/tests") {
    createVenv(reqFile: 'requirements.txt')
    withVenv {
      try {
        sh "python -m pytest -v ${guiOption} --junitxml=pytest_result.xml"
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
      // Needs the Experimental scope (infr_apps develop) and devices metadata for host
      // software (https://github.com/xmos/infr_apps/pull/300). Change to a release tag
      // when a release includes both.
      defaultValue: 'feature/host_devices',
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
            stage('Archive') {
              steps {
                // Makes host_xvf_gui_sw.zip for the software release. host_ has no
                // default archive type; 'lib' archives this repository only. Keep this
                // stage last: it runs git clean, which deletes dist/.
                archiveSandbox(repoName: REPO_NAME, archiveType: 'lib')
              }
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
              // The macOS agent runs as a background service and cannot open
              // windows, so the window tests are skipped there. See
              // https://github.com/xmos/host_xvf_gui/issues/1
              runHostTests(false)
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
              runHostTests(true)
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
