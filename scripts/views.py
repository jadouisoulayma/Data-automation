from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib.auth import login, logout, authenticate
from django.contrib import messages
from django.http import FileResponse, JsonResponse, StreamingHttpResponse
from django.core.files.base import ContentFile
from .models import Script, ScriptExecution, AdminFile
import subprocess
import sys
import os
import tempfile
from io import StringIO
import traceback
import time
import json


def login_view(request):
    """Login page - no signup allowed"""
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        user = authenticate(request, username=username, password=password)
        
        if user is not None:
            login(request, user)
            return redirect('dashboard')
        else:
            messages.error(request, 'Nom d\'utilisateur ou mot de passe incorrect')
    
    return render(request, 'scripts/login.html')


def logout_view(request):
    """Logout user"""
    logout(request)
    return redirect('login')


@login_required
def dashboard(request):
    """Main dashboard showing user's scripts"""
    scripts = Script.objects.filter(user=request.user)
    recent_executions = ScriptExecution.objects.filter(user=request.user)[:10]
    
    context = {
        'scripts': scripts,
        'recent_executions': recent_executions,
    }
    return render(request, 'scripts/dashboard.html', context)


@login_required
def script_create(request):
    """Create a new script"""
    if request.method == 'POST':
        name = request.POST.get('name')
        description = request.POST.get('description', '')
        code = request.POST.get('code', '')
        
        # Parse default variables
        var_names = request.POST.getlist('default_var_name[]')
        default_variables = [name.strip() for name in var_names if name.strip()]
        
        script = Script.objects.create(
            name=name,
            description=description,
            code=code,
            default_variables=default_variables,
            user=request.user
        )
        messages.success(request, 'Script créé avec succès!')
        return redirect('script_detail', pk=script.pk)
    
    return render(request, 'scripts/script_form.html')


@login_required
def script_detail(request, pk):
    """View and edit script details"""
    script = get_object_or_404(Script, pk=pk, user=request.user)
    executions = script.executions.all()[:10]
    
    context = {
        'script': script,
        'executions': executions,
    }
    return render(request, 'scripts/script_detail.html', context)


@login_required
def script_edit(request, pk):
    """Edit script"""
    script = get_object_or_404(Script, pk=pk, user=request.user)
    
    if request.method == 'POST':
        script.name = request.POST.get('name')
        script.description = request.POST.get('description', '')
        script.code = request.POST.get('code', '')
        
        # Parse default variables
        var_names = request.POST.getlist('default_var_name[]')
        script.default_variables = [name.strip() for name in var_names if name.strip()]
        
        script.save()
        messages.success(request, 'Script mis à jour!')
        return redirect('script_detail', pk=script.pk)
    
    context = {'script': script}
    return render(request, 'scripts/script_form.html', context)


@login_required
def script_delete(request, pk):
    """Delete script"""
    script = get_object_or_404(Script, pk=pk, user=request.user)
    
    if request.method == 'POST':
        script.delete()
        messages.success(request, 'Script supprimé!')
        return redirect('dashboard')
    
    return render(request, 'scripts/script_confirm_delete.html', {'script': script})


@login_required
def script_execute(request, pk):
    """Execute a script"""
    script = get_object_or_404(Script, pk=pk, user=request.user)
    
    if request.method == 'POST':
        # Parse custom variables
        var_names = request.POST.getlist('var_name[]')
        var_values = request.POST.getlist('var_value[]')
        variables = {}
        for name, value in zip(var_names, var_values):
            if name.strip() and value.strip():  # Only add non-empty variables
                variables[name.strip()] = value.strip()
        
        # Create execution record
        execution = ScriptExecution.objects.create(
            script=script,
            user=request.user,
            status='running',
            variables=variables
        )
        
        # Handle input file if provided
        input_file_path = None
        if 'input_file' in request.FILES:
            input_file = request.FILES['input_file']
            execution.input_file = input_file
            execution.save()
            input_file_path = execution.input_file.path
        
        # Redirect to real-time execution page
        return redirect('execution_realtime', pk=execution.pk)
    
    return render(request, 'scripts/script_execute.html', {'script': script})

@login_required
def execution_realtime(request, pk):
    """Show real-time execution page"""
    execution = get_object_or_404(ScriptExecution, pk=pk, user=request.user)
    return render(request, 'scripts/execution_realtime.html', {'execution': execution})


@login_required
def execution_stream(request, pk):
    """Stream script execution output in real-time"""
    execution = get_object_or_404(ScriptExecution, pk=pk, user=request.user)
    script = execution.script
    
    def generate():
        # Send initial message
        yield f"data: {json.dumps({'type': 'start', 'message': 'Démarrage de l exécution...'})}\n\n"
        time.sleep(0.5)
        
        # Create temporary file for script
        with tempfile.NamedTemporaryFile(mode='w', suffix='.py', delete=False, encoding='utf-8') as temp_script:
              temp_script.write(script.code)
              temp_script_path = temp_script.name
        
        try:
            # Prepare environment
            env = os.environ.copy()
            if execution.input_file:
                env['INPUT_FILE'] = execution.input_file.path
                yield f"data: {json.dumps({'type': 'log', 'message': f'📁 Fichier d entrée: {execution.get_input_filename()}'})}\n\n"
            
            # Add custom variables to environment
            if execution.variables:
                yield f"data: {json.dumps({'type': 'log', 'message': '🔧 Variables personnalisées:'})}\n\n"
                for var_name, var_value in execution.variables.items():
                    env[var_name] = str(var_value)
                    yield f"data: {json.dumps({'type': 'log', 'message': f'   • {var_name} = {var_value}'})}\n\n"
            
            yield f"data: {json.dumps({'type': 'log', 'message': '▶️  Exécution du script...'})}\n\n"
            yield f"data: {json.dumps({'type': 'log', 'message': '─' * 60})}\n\n"
            
            # Execute script with real-time output
            env['PYTHONIOENCODING'] = 'utf-8'
            process = subprocess.Popen(
                  [sys.executable, '-u', temp_script_path],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    env=env,
                    cwd=os.path.dirname(temp_script_path),
                    bufsize=1
                    )
            
            # Collect all output for saving
            all_output = []
            all_errors = []
            
            # Read output line by line in real-time
            import select
            while True:
                # Check if process is still running
                if process.poll() is not None:
                    # Process finished, read remaining output
                    remaining_out = process.stdout.read()
                    remaining_err = process.stderr.read()
                    
                    if remaining_out:
                        for line in remaining_out.splitlines():
                            if line.strip():
                                all_output.append(line)
                                yield f"data: {json.dumps({'type': 'stdout', 'message': line})}\n\n"
                    
                    if remaining_err:
                        for line in remaining_err.splitlines():
                            if line.strip():
                                all_errors.append(line)
                                yield f"data: {json.dumps({'type': 'stderr', 'message': line})}\n\n"
                    break
                
                # Read available output
                line = process.stdout.readline()
                if line:
                    line = line.rstrip()
                    all_output.append(line)
                    yield f"data: {json.dumps({'type': 'stdout', 'message': line})}\n\n"
                
                # Read available errors
                err_line = process.stderr.readline()
                if err_line:
                    err_line = err_line.rstrip()
                    all_errors.append(err_line)
                    yield f"data: {json.dumps({'type': 'stderr', 'message': err_line})}\n\n"
                
                time.sleep(0.1)
            
            # Get return code
            return_code = process.returncode
            
            yield f"data: {json.dumps({'type': 'log', 'message': '─' * 60})}\n\n"
            
            # Save logs
            logs = ""
            if all_output:
                logs += "STDOUT:\n" + "\n".join(all_output) + "\n\n"
            if all_errors:
                logs += "STDERR:\n" + "\n".join(all_errors)
            
            execution.logs = logs if logs else "Aucune sortie"
            
            # Check for output file
            output_file_path = os.path.join(os.path.dirname(temp_script_path), 'output.xlsx')
            if os.path.exists(output_file_path):
                with open(output_file_path, 'rb') as f:
                    execution.output_file.save('output.xlsx', ContentFile(f.read()))
                os.remove(output_file_path)
                yield f"data: {json.dumps({'type': 'log', 'message': '💾 Fichier de sortie créé'})}\n\n"
            
            # Update status
            if return_code == 0:
                execution.status = 'success'
                yield f"data: {json.dumps({'type': 'success', 'message': '✅ Exécution terminée avec succès!', 'execution_id': execution.pk})}\n\n"
            else:
                execution.status = 'error'
                yield f"data: {json.dumps({'type': 'error', 'message': f'❌ Erreur: Code de retour {return_code}', 'execution_id': execution.pk})}\n\n"
            
            execution.save()
            
        except Exception as e:
            error_msg = f"Erreur d'exécution:\n{traceback.format_exc()}"
            execution.logs = error_msg
            execution.status = 'error'
            execution.save()
            yield f"data: {json.dumps({'type': 'error', 'message': f'❌ Erreur: {str(e)}', 'execution_id': execution.pk})}\n\n"
        
        finally:
            # Clean up
            if os.path.exists(temp_script_path):
                os.remove(temp_script_path)
            yield f"data: {json.dumps({'type': 'end'})}\n\n"
    
    response = StreamingHttpResponse(generate(), content_type='text/event-stream')
    response['Cache-Control'] = 'no-cache'
    response['X-Accel-Buffering'] = 'no'
    return response


@login_required
def execution_detail(request, pk):
    """View execution details and logs"""
    execution = get_object_or_404(ScriptExecution, pk=pk, user=request.user)
    
    context = {
        'execution': execution,
    }
    return render(request, 'scripts/execution_detail.html', context)


@login_required
def execution_history(request):
    """View all executions for current user"""
    executions = ScriptExecution.objects.filter(user=request.user)
    
    context = {
        'executions': executions,
    }
    return render(request, 'scripts/execution_history.html', context)


@login_required
def download_file(request, pk, file_type):
    """Download input or output file"""
    execution = get_object_or_404(ScriptExecution, pk=pk, user=request.user)
    
    if file_type == 'input' and execution.input_file:
        return FileResponse(execution.input_file.open('rb'), as_attachment=True)
    elif file_type == 'output' and execution.output_file:
        return FileResponse(execution.output_file.open('rb'), as_attachment=True)
    
    messages.error(request, 'Fichier non trouvé')
    return redirect('execution_detail', pk=pk)


@login_required
def excel_explorer(request):
    """Excel Explorer - View and manipulate Excel files without storage"""
    return render(request, 'scripts/excel_explorer.html')


@login_required
def admin_files(request):
    """Admin Files - Manage project files (models, env, configs)"""
    files = AdminFile.objects.all()
    
    if request.method == 'POST':
        name = request.POST.get('name')
        description = request.POST.get('description', '')
        file_type = request.POST.get('file_type')
        uploaded_file = request.FILES.get('file')
        
        if name and file_type and uploaded_file:
            admin_file = AdminFile.objects.create(
                name=name,
                description=description,
                file=uploaded_file,
                file_type=file_type,
                uploaded_by=request.user
            )
            messages.success(request, f'Fichier "{name}" importé avec succès')
            return redirect('admin_files')
        else:
            messages.error(request, 'Veuillez remplir tous les champs requis')
    
    context = {
        'files': files,
    }
    return render(request, 'scripts/admin_files.html', context)


@login_required
def admin_file_delete(request, pk):
    """Delete an admin file"""
    admin_file = get_object_or_404(AdminFile, pk=pk)
    filename = admin_file.name
    admin_file.delete()
    messages.success(request, f'Fichier "{filename}" supprimé avec succès')
    return redirect('admin_files')


@login_required
def admin_file_download(request, pk):
    """Download an admin file"""
    admin_file = get_object_or_404(AdminFile, pk=pk)
    return FileResponse(admin_file.file.open('rb'), as_attachment=True)

