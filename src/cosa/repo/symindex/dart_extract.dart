// Extract declarations from Dart files with the analyzer's syntactic parser (no resolution).
// stdin : JSON { "root": "<abs dir>", "files": [ "<abs path>", ... ] }
// stdout: JSON { "records": [ { file, name, kind, sig, doc, pin_text, line, start_line, end_line, public } ... ], "parse_errors": { file: count } }
//         line is the declaration's first token; start_line is the first line of its /// comment or annotations, or line
//         when it has none, so a search hit on a doc comment falls inside the definition it documents.
//         (file relative to root). A file with parse errors yields no records: error recovery can move a
//         declaration into the wrong scope, and a wrong scope is worse than a named gap.
// pin_text joins the declaration's token lexemes with one space. Comments are not tokens, so a
// comment or whitespace edit never changes it.
//
// With "bodies": true in the request the output is instead { defs, scanned, skipped, parse_errors }, for
// the duplicate check. Without the flag the output is exactly what it was.
// defs holds one entry per function, method, constructor, getter, setter or operator that has a block or
// expression body: the record above plus end_line, text (the declaration without its annotations, dedented),
// calls, declared (parameter and local names) and kinds (the pre-order node kind names of the body, comments
// left out, names erased and number and string literals folded into "Literal"). Closures and local functions
// are never entries of their own.
// scanned holds { file, function_like_total, anonymous_walked } per file read: the total counts every block or
// expression body by a visitor of its own, anonymous_walked counts the closures and local functions, so
// entries + anonymous_walked == function_like_total when the walk over declarations missed nothing.
// skipped holds the files that could not be read or had parse errors.
import 'dart:convert';
import 'dart:io';

import 'package:analyzer/dart/ast/ast.dart';
import 'package:analyzer/dart/ast/token.dart';
import 'package:analyzer/dart/ast/visitor.dart';
import 'package:analyzer/dart/analysis/results.dart';
import 'package:analyzer/dart/analysis/utilities.dart';

final List<Map<String, Object>> out = [];
final Map<String, int> parseErrors = {};
final List<Map<String, Object>> defs = [];
final List<Map<String, Object>> scanned = [];
final List<String> skipped = [];
const maxCalls = 50;
bool bodies = false;
String content = '';

bool hasBody( FunctionBody? body ) => body is BlockFunctionBody || body is ExpressionFunctionBody;

// The body of a declaration that can be judged, or null for a container such as a class.
FunctionBody? bodyOf( AstNode node ) {
  if ( node is FunctionDeclaration ) return node.functionExpression.body;
  if ( node is MethodDeclaration ) return node.body;
  if ( node is ConstructorDeclaration ) return node.body;
  return null;
}

// Every function body of a file, counted without using the walk over declarations.
class BodyCounter extends RecursiveAstVisitor<void> {
  int count = 0;
  @override
  void visitBlockFunctionBody( BlockFunctionBody node ) {
    count++;
    super.visitBlockFunctionBody( node );
  }

  @override
  void visitExpressionFunctionBody( ExpressionFunctionBody node ) {
    count++;
    super.visitExpressionFunctionBody( node );
  }
}

// The bodies of closures and local functions, which are never reported on their own.
class AnonymousCounter extends RecursiveAstVisitor<void> {
  int count = 0;
  @override
  void visitFunctionExpression( FunctionExpression node ) {
    final parent = node.parent;
    final declared = parent is FunctionDeclaration && parent.parent is! FunctionDeclarationStatement;
    if ( !declared && hasBody( node.body ) ) count++;
    super.visitFunctionExpression( node );
  }
}

String kindName( AstNode node ) {
  if ( node is IntegerLiteral || node is DoubleLiteral || node is SimpleStringLiteral ) return 'Literal';
  final name = node.runtimeType.toString();
  return name.endsWith( 'Impl' ) ? name.substring( 0, name.length - 4 ) : name;
}

class KindCollector extends UnifyingAstVisitor<void> {
  final List<String> kinds = [];
  @override
  void visitNode( AstNode node ) {
    kinds.add( kindName( node ) );
    node.visitChildren( this );
  }

  @override
  void visitComment( Comment node ) {}
}

// The distinct names called, in the order a pre-order walk meets them.
class CallCollector extends RecursiveAstVisitor<void> {
  final Set<String> names = <String>{};
  void add( String name ) {
    if ( names.length < maxCalls ) names.add( name );
  }

  @override
  void visitMethodInvocation( MethodInvocation node ) {
    add( node.methodName.name );
    super.visitMethodInvocation( node );
  }

  @override
  void visitInstanceCreationExpression( InstanceCreationExpression node ) {
    add( node.constructorName.name?.name ?? node.constructorName.type.name2.lexeme );
    super.visitInstanceCreationExpression( node );
  }
}

// The parameter and local names a declaration declares, once each, never its own name.
class DeclaredCollector extends RecursiveAstVisitor<void> {
  final Set<String> names = <String>{};
  void add( Token? token ) {
    if ( token != null ) names.add( token.lexeme );
  }

  @override
  void visitSimpleFormalParameter( SimpleFormalParameter node ) {
    add( node.name );
    super.visitSimpleFormalParameter( node );
  }

  @override
  void visitFieldFormalParameter( FieldFormalParameter node ) {
    add( node.name );
    super.visitFieldFormalParameter( node );
  }

  @override
  void visitSuperFormalParameter( SuperFormalParameter node ) {
    add( node.name );
    super.visitSuperFormalParameter( node );
  }

  @override
  void visitFunctionTypedFormalParameter( FunctionTypedFormalParameter node ) {
    add( node.name );
    super.visitFunctionTypedFormalParameter( node );
  }

  @override
  void visitVariableDeclaration( VariableDeclaration node ) {
    add( node.name );
    super.visitVariableDeclaration( node );
  }

  @override
  void visitDeclaredIdentifier( DeclaredIdentifier node ) {
    add( node.name );
    super.visitDeclaredIdentifier( node );
  }

  @override
  void visitDeclaredVariablePattern( DeclaredVariablePattern node ) {
    add( node.name );
    super.visitDeclaredVariablePattern( node );
  }

  @override
  void visitCatchClause( CatchClause node ) {
    add( node.exceptionParameter?.name );
    add( node.stackTraceParameter?.name );
    super.visitCatchClause( node );
  }

  @override
  void visitFunctionDeclaration( FunctionDeclaration node ) {
    add( node.name );
    super.visitFunctionDeclaration( node );
  }
}

// The source from start to end without the indentation of the line it starts on.
String dedented( CompilationUnit unit, int start, int end ) {
  final lineStart = unit.lineInfo.getOffsetOfLine( unit.lineInfo.getLocation( start ).lineNumber - 1 );
  final indent = RegExp( r'^[ \t]*' ).firstMatch( content.substring( lineStart, start ) )![0]!;
  final lines = content.substring( start, end ).split( '\n' );
  return [ lines.first, ...lines.skip( 1 ).map( ( l ) => indent.isNotEmpty && l.startsWith( indent ) ? l.substring( indent.length ) : l ) ].join( '\n' );
}

Map<String, Object> bodyFields( CompilationUnit unit, AnnotatedNode node, FunctionBody body ) {
  final calls = CallCollector();
  node.visitChildren( calls );
  final declared = DeclaredCollector();
  node.visitChildren( declared );
  final kinds = KindCollector();
  body.accept( kinds );
  return {
    'end_line': unit.lineInfo.getLocation( node.end ).lineNumber,
    'text': dedented( unit, node.firstTokenAfterCommentAndMetadata.offset, node.end ),
    'calls': calls.names.toList(),
    'declared': declared.names.toList(),
    'kinds': kinds.kinds,
  };
}

String relPath( String root, String abs ) {
  final r = root.endsWith( '/' ) ? root : '$root/';
  return abs.startsWith( r ) ? abs.substring( r.length ) : abs;
}

String firstDocLine( AnnotatedNode node ) {
  final doc = node.documentationComment;
  if ( doc == null ) return '';
  for ( final tok in doc.tokens ) {
    var text = tok.lexeme;
    text = text.replaceFirst( RegExp( r'^\s*(///|/\*\*)' ), '' ).replaceFirst( RegExp( r'\*/\s*$' ), '' );
    text = text.replaceFirst( RegExp( r'^\s*\*' ), '' ).trim();
    if ( text.isNotEmpty ) return text;
  }
  return '';
}

Token startToken( AnnotatedNode node ) =>
    node.metadata.isNotEmpty ? node.metadata.first.beginToken : node.firstTokenAfterCommentAndMetadata;

String pinText( AnnotatedNode node ) {
  final parts = <String>[];
  Token? t = startToken( node );
  final end = node.endToken;
  while ( t != null ) {
    parts.add( t.lexeme );
    if ( identical( t, end ) || t.isEof ) break;
    t = t.next;
  }
  return parts.join( ' ' );
}

String sigOf( TypeParameterList? tp, FormalParameterList? params, TypeAnnotation? ret ) {
  final g = tp == null ? '' : tp.toSource();
  final p = params == null ? '' : params.toSource().replaceAll( RegExp( r'\s+' ), ' ' );
  final r = ret == null ? '' : ': ${ret.toSource()}';
  return '$g$p$r';
}

void emit( String file, CompilationUnit unit, String name, String kind, String sig, AnnotatedNode node, bool isPublic ) {
  final record = <String, Object>{
    'file': file,
    'name': name,
    'kind': kind,
    'sig': sig,
    'doc': firstDocLine( node ),
    'pin_text': pinText( node ),
    'line': unit.lineInfo.getLocation( node.firstTokenAfterCommentAndMetadata.offset ).lineNumber,
    'start_line': unit.lineInfo.getLocation( node.offset ).lineNumber,
    'end_line': unit.lineInfo.getLocation( node.end ).lineNumber,
    'public': isPublic,
  };
  if ( !bodies ) {
    out.add( record );
    return;
  }
  final body = bodyOf( node );
  if ( body != null && hasBody( body ) ) defs.add( record..addAll( bodyFields( unit, node, body ) ) );
}

// A member is public only when its owner is too: `shown` in `class _Hidden` cannot be reached from outside the library.
void members( String file, CompilationUnit unit, String owner, bool ownerPublic, NodeList<ClassMember> list ) {
  for ( final m in list ) {
    if ( m is MethodDeclaration ) {
      final n = m.name.lexeme;
      final label = m.isGetter ? 'get $n' : ( m.isSetter ? 'set $n' : n );
      emit( file, unit, '$owner.$label', 'method', sigOf( m.typeParameters, m.parameters, m.returnType ), m, ownerPublic && !n.startsWith( '_' ) );
    } else if ( m is ConstructorDeclaration ) {
      final n = m.name?.lexeme;
      emit( file, unit, n == null ? '$owner.$owner' : '$owner.$owner.$n', 'constructor',
          sigOf( null, m.parameters, null ), m, ownerPublic && ( n == null || !n.startsWith( '_' ) ) );
    }
  }
}

String extensionName( ExtensionDeclaration d ) {
  final n = d.name?.lexeme;
  if ( n != null ) return n;
  return 'extension_on_${( d.onClause?.extendedType.toSource() ?? 'unknown' ).replaceAll( RegExp( r'[^A-Za-z0-9_]' ), '_' )}';
}

void main() {
  final req = jsonDecode( stdin.readLineSync()! ) as Map<String, dynamic>;
  final root = req['root'] as String;
  bodies = req['bodies'] == true;
  for ( final abs in ( req['files'] as List ).cast<String>() ) {
    final file = relPath( root, abs );
    final ParseStringResult result;
    try {
      content = utf8.decode( File( abs ).readAsBytesSync(), allowMalformed: true );
      result = parseString( content: content, path: abs, throwIfDiagnostics: false );
    } on Object catch ( e ) {
      stderr.writeln( '$file: skipped, $e' );
      skipped.add( file );
      continue;
    }
    if ( result.errors.isNotEmpty ) {
      parseErrors[file] = result.errors.length;
      skipped.add( file );
      continue;
    }
    final unit = result.unit;
    if ( bodies ) {
      final total = BodyCounter();
      unit.accept( total );
      final anonymous = AnonymousCounter();
      unit.accept( anonymous );
      scanned.add( { 'file': file, 'function_like_total': total.count, 'anonymous_walked': anonymous.count } );
    }
    for ( final d in unit.declarations ) {
      if ( d is FunctionDeclaration ) {
        final n = d.name.lexeme;
        final label = d.isGetter ? 'get $n' : ( d.isSetter ? 'set $n' : n );
        emit( file, unit, label, 'function', sigOf( d.functionExpression.typeParameters, d.functionExpression.parameters, d.returnType ), d, !n.startsWith( '_' ) );
      } else if ( d is ClassDeclaration ) {
        final n = d.name.lexeme;
        emit( file, unit, n, 'class', '', d, !n.startsWith( '_' ) );
        members( file, unit, n, !n.startsWith( '_' ), d.members );
      } else if ( d is MixinDeclaration ) {
        final n = d.name.lexeme;
        emit( file, unit, n, 'mixin', '', d, !n.startsWith( '_' ) );
        members( file, unit, n, !n.startsWith( '_' ), d.members );
      } else if ( d is EnumDeclaration ) {
        final n = d.name.lexeme;
        emit( file, unit, n, 'enum', '', d, !n.startsWith( '_' ) );
        members( file, unit, n, !n.startsWith( '_' ), d.members );
      } else if ( d is ExtensionDeclaration ) {
        final n = extensionName( d );
        emit( file, unit, n, 'extension', '', d, !n.startsWith( '_' ) );
        members( file, unit, n, !n.startsWith( '_' ), d.members );
      } else if ( d is ExtensionTypeDeclaration ) {
        final n = d.name.lexeme;
        emit( file, unit, n, 'class', '', d, !n.startsWith( '_' ) );
        members( file, unit, n, !n.startsWith( '_' ), d.members );
      }
    }
  }
  stdout.write( jsonEncode( bodies
      ? { 'defs': defs, 'scanned': scanned, 'skipped': skipped, 'parse_errors': parseErrors }
      : { 'records': out, 'parse_errors': parseErrors } ) );
}
